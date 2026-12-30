#!/usr/bin/env python3
"""Deploy a small allowlisted static bundle. No R2, origin, or runtime secrets."""
import argparse, base64, configparser, hashlib, json, time
from pathlib import Path
import subprocess
import requests

HOST="solar-panel-astronomy.symmachus.org"
WORKER="solar-panel-astronomy"
ZONE="symmachus.org"
FILES={"index.html":"text/html; charset=utf-8","results.json":"application/json","paint-the-sky.png":"image/png","sky-ratio.png":"image/png","lunar-sky.png":"image/png","moon-phase.png":"image/png"}
BASE="https://api.cloudflare.com/client/v4"

def build(output):
    files={}
    for name,ctype in FILES.items():
        content=(output/name).read_bytes()
        files["/"+name]={"type":ctype,"content":base64.b64encode(content).decode(),"etag":'"'+hashlib.sha256(content).hexdigest()+'"',"size":len(content)}
    files["/"]=files["/index.html"]
    return "const files="+json.dumps(files,separators=(",",":"))+";\n"+"""export default {async fetch(req) {
      if (!['GET','HEAD'].includes(req.method)) return new Response('Method not allowed',{status:405,headers:{Allow:'GET, HEAD'}});
      const path=new URL(req.url).pathname, file=Object.hasOwn(files,path)?files[path]:null;
      if (!file) return new Response('Not found',{status:404});
      const headers={'Content-Type':file.type,'ETag':file.etag,'Cache-Control':'public,max-age=3600','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",'Referrer-Policy':'no-referrer'};
      if (req.headers.get('If-None-Match')===file.etag) return new Response(null,{status:304,headers});
      headers['Content-Length']=String(file.size);
      if (req.method==='HEAD') return new Response(null,{headers});
      const bytes=atob(file.content), body=new Uint8Array(bytes.length);
      for(let i=0;i<bytes.length;i++) body[i]=bytes.charCodeAt(i);
      return new Response(body,{headers});
    }};\n"""

def cf_session(config):
    c=configparser.ConfigParser()
    if not c.read(config): raise RuntimeError("Missing Cloudflare config")
    s=requests.Session()
    cf=c["cloudflare"]
    if "api_token" in cf:
        s.headers["Authorization"]="Bearer "+cf["api_token"]
    else:
        s.headers.update({"X-Auth-Key":cf["api_key"],"X-Auth-Email":cf["email"]})
    return s
def api(s,method,path,**kwargs):
    r=s.request(method,BASE+path,timeout=60,**kwargs)
    result=r.json()
    if not result.get("success"):
        raise RuntimeError(f"Cloudflare {method} {path}: HTTP {r.status_code}, error codes {[x.get('code') for x in result.get('errors',[])]}")
    return result.get("result")
def public_request(path,method="GET"):
    # Public resolver avoids checking a stale negative entry in the home LAN
    # DNS cache after first-time domain provisioning. TLS still validates the
    # requested hostname; neither the DNS query nor response contains secrets.
    got=subprocess.run(["curl","--doh-url","https://cloudflare-dns.com/dns-query","--silent","--show-error","--max-time","20","--request",method,"--write-out","%{http_code}","https://"+HOST+path],capture_output=True,timeout=25,check=True)
    return int(got.stdout[-3:]),got.stdout[:-3]

def verify(output):
    for n in FILES:
        path="/" if n=="index.html" else "/"+n
        expected=(output/n).read_bytes()
        for attempt in range(12):
            try:
                status,body=public_request(path+"?release="+hashlib.sha256(expected).hexdigest()[:12])
                if status==200 and body==expected: break
            except (subprocess.SubprocessError,ValueError): pass
            time.sleep(10)
        else: raise RuntimeError(f"Public verification failed for {path}")
        print("Verified",path,len(expected),"bytes",flush=True)
    for path in ["/config.ini","/private.csv","/../private.csv","/constructor"]:
        status,_=public_request(path)
        if status!=404: raise RuntimeError("Unexpected nonpublic response")
    status,_=public_request("/",method="POST")
    if status!=405: raise RuntimeError("Unexpected method status")
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--config",type=Path,default=Path.home()/".cloudflare.key")
    p.add_argument("--attach-domain",action="store_true",help="Initial deployment only")
    p.add_argument("--bundle-only",type=Path)
    p.add_argument("--verify-only",action="store_true")
    a=p.parse_args()
    if a.verify_only: verify(a.output); return
    script=build(a.output).encode()
    if len(script)>2_500_000: raise RuntimeError("Static bundle unexpectedly large")
    if a.bundle_only: a.bundle_only.write_bytes(script);return
    s=cf_session(a.config)
    zones=api(s,"GET","/zones",params={"name":ZONE})
    if len(zones)!=1: raise RuntimeError("Unexpected zone")
    zone=zones[0]; acct=zone["account"]["id"]; zid=zone["id"]
    base=f"/accounts/{acct}/workers"
    domains=api(s,"GET",base+"/domains")
    matches=[x for x in domains if x["hostname"]==HOST]
    if matches and any(x["service"]!=WORKER for x in matches):
        raise RuntimeError("Hostname belongs to another worker")
    if not matches:
        if not a.attach_domain: raise RuntimeError("No custom domain; initial attach required")
        if api(s,"GET",f"/zones/{zid}/dns_records",params={"name":HOST}):
            raise RuntimeError("Existing DNS; refusing replacement")
        scripts=api(s,"GET",base+"/scripts")
        if any(x["id"]==WORKER for x in scripts):
            raise RuntimeError("Worker already exists without expected domain; audit before changing")
    meta={"main_module":"worker.mjs","compatibility_date":"2026-12-01","bindings":[]}
    api(s,"PUT",base+"/scripts/"+WORKER,files={"metadata":(None,json.dumps(meta),"application/json"),"worker.mjs":("worker.mjs",script,"application/javascript+module")})
    if not matches:
        api(s,"POST",base+"/scripts/"+WORKER+"/subdomain",json={"enabled":False,"previews_enabled":False})
        api(s,"PUT",base+"/domains",json={"hostname":HOST,"service":WORKER,"zone_id":zid,"environment":"production","enabled":True,"previews_enabled":False})
    print("Deployed static worker",len(script),"bytes",flush=True)
    verify(a.output)
if __name__=="__main__":main()
