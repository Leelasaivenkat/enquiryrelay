"""Command line interface for EnquiryRelay."""
import argparse, json, sys, os, sqlite3
from pathlib import Path
from . import core,web
def emit(obj):
    print(json.dumps(obj,ensure_ascii=False,indent=2,default=str))
def main(argv=None):
    p=argparse.ArgumentParser(prog="python -m enquiryrelay",description="Local inquiry-to-review automation. Never sends external messages.")
    p.add_argument("--db",default="relay-data/relay.sqlite3",help="Local SQLite path")
    sub=p.add_subparsers(dest="command",required=True)
    q=sub.add_parser("serve");q.add_argument("--port",type=int,default=8765)
    sub.add_parser("sample")
    q=sub.add_parser("import");q.add_argument("csv")
    q=sub.add_parser("add");q.add_argument("--source",required=True);q.add_argument("--external-id",default="");q.add_argument("--name",required=True);q.add_argument("--email",required=True);q.add_argument("--message",required=True);q.add_argument("--reply-permission",choices=("yes","no"),default="no")
    q=sub.add_parser("list");q.add_argument("--state")
    q=sub.add_parser("view");q.add_argument("id",type=int)
    q=sub.add_parser("edit");q.add_argument("id",type=int);q.add_argument("--revision",type=int,required=True);q.add_argument("--subject",required=True);q.add_argument("--body-file",required=True)
    q=sub.add_parser("approve");q.add_argument("id",type=int);q.add_argument("--revision",type=int,required=True);q.add_argument("--digest",required=True);q.add_argument("--due");q.add_argument("--confirm-local-only",action="store_true",required=True)
    q=sub.add_parser("tick");q.add_argument("--limit",type=int,default=50)
    q=sub.add_parser("draft");q.add_argument("id",type=int);q.add_argument("--output",required=True)
    q=sub.add_parser("sent");q.add_argument("id",type=int);q.add_argument("--revision",type=int,required=True);q.add_argument("--days",type=int,default=2);q.add_argument("--confirm-manually-sent",action="store_true",required=True)
    q=sub.add_parser("close");q.add_argument("id",type=int);q.add_argument("--revision",type=int,required=True);q.add_argument("--confirm",action="store_true",required=True)
    sub.add_parser("digest")
    q=sub.add_parser("export");q.add_argument("--output",required=True)
    a=p.parse_args(argv)
    old_umask=os.umask(0o077)
    c=None
    try:
        if a.command=="serve":
            if not 1024<=a.port<=65535: raise core.RelayError("Port must be 1024–65535.")
            c=core.db_open(a.db); c.close();c=None
            web.serve(a.db,a.port);return 0
        c=core.db_open(a.db)
        if a.command=="sample":emit(core.import_csv(c,web.SAMPLE.read_text(encoding="utf-8")))
        elif a.command=="import":emit(core.import_csv(c,Path(a.csv).read_text(encoding="utf-8-sig")))
        elif a.command=="add":
            i,new=core.intake(c,{k:getattr(a,k) for k in core.FIELDS});emit({"id":i,"created":new})
        elif a.command=="list":emit([{k:r[k] for k in ("id","name","intent","owner","state","revision","created")} for r in core.list_leads(c,a.state)])
        elif a.command=="view":
            r=core.lead(c,a.id);emit({**dict(r),"approval_digest":core.version_digest(r)})
        elif a.command=="edit":core.edit(c,a.id,a.revision,a.subject,Path(a.body_file).read_text(encoding="utf-8"));emit({"status":"review","note":"Previous approval invalidated."})
        elif a.command=="approve":core.approve(c,a.id,a.revision,a.digest,a.due);emit({"status":"queued","note":"Local preparation only, nothing sent."})
        elif a.command=="tick":emit(core.tick(c,limit=a.limit))
        elif a.command=="draft":write_new(a.output,core.eml_bytes(c,a.id));emit({"status":"downloaded","path":a.output,"note":"Unsent local draft."})
        elif a.command=="sent":core.mark_sent(c,a.id,a.revision,a.days);emit({"status":"sent_manually","note":"Internal reminder scheduled, Relay did not send."})
        elif a.command=="close":core.close(c,a.id,a.revision);emit({"status":"closed"})
        elif a.command=="digest":emit(core.digest(c))
        elif a.command=="export":write_new(a.output,core.export_csv(c));emit({"status":"exported","path":a.output})
        return 0
    except (core.RelayError,OSError,UnicodeError,sqlite3.Error) as e:
        print("Error:",e,file=sys.stderr);return 2
    finally:
        if c:c.close()
        os.umask(old_umask)

def write_new(path,data):
    # No overwrite, no parent creation; explicit user-selected local destination.
    with open(path,"xb") as f: f.write(data)

if __name__=="__main__": raise SystemExit(main())
