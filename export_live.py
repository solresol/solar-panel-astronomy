#!/usr/bin/env python3
"""Read-only bounded incremental export, executed on Merah; stdout CSV stays private."""
import argparse, configparser, csv, sys, gzip, io
import psycopg2

SQL = {
    "rounded": """SELECT when_recorded_rounded AS ts,watts FROM production_rounded_off WHERE when_recorded_rounded >= %s AND when_recorded_rounded < %s ORDER BY 1""",
    "production": """SELECT date_trunc('hour',when_recorded) + interval '5 min' * round(date_part('minute',when_recorded)/5.0) AS ts,avg(watts) AS watts,count(*) AS samples
      FROM production WHERE when_recorded >= %s AND when_recorded < %s GROUP BY 1 ORDER BY 1""",
    "weather": """SELECT date_bin('1 hour'::interval,when_recorded,'2000-01-01 UTC'::timestamptz) AS ts,avg(clouds) AS clouds,avg(temperature) AS temperature
      FROM weather WHERE when_recorded >= %s AND when_recorded < %s GROUP BY 1 ORDER BY 1""",
}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("kind",choices=SQL)
    p.add_argument("--gzip",action="store_true")
    p.add_argument("--start",required=True)
    p.add_argument("--end",required=True)
    p.add_argument("--config",default="/home/gregb/devel/weather/config.ini")
    a=p.parse_args()
    c=configparser.ConfigParser()
    if not c.read(a.config): p.error("Cannot read DB config")
    with psycopg2.connect(**dict(c["database"])) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10min'")
            cur.execute("SET LOCAL TimeZone='UTC'")
            cur.execute(SQL[a.kind],(a.start,a.end))
            out=io.TextIOWrapper(gzip.GzipFile(fileobj=sys.stdout.buffer,mode="wb",compresslevel=6),encoding="utf-8",newline="") if a.gzip else sys.stdout
            try:
                w=csv.writer(out); w.writerow([d.name for d in cur.description]); w.writerows(cur)
            finally:
                if a.gzip: out.close()
if __name__=="__main__": main()
