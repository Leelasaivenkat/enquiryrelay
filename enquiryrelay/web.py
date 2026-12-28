"""Server-rendered loopback-only interface. No third-party assets or external requests."""
from __future__ import annotations
import argparse, html, json, secrets, sys, threading, sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from pathlib import Path
from . import core

ROOT=Path(__file__).parent
SAMPLE=ROOT/"sample.csv"
STATES={"review":"Review draft","queued":"Scheduled","outbox":"Local outbox","sent":"Manually sent","followup":"Follow-up due","closed":"Closed","blocked":"Reply blocked","failed":"Worker failed"}
def h(x): return html.escape(str(x),quote=True)
def nav(label,path): return f'<a href="{h(path)}">{h(label)}</a>'
def hidden(name,val): return f'<input type="hidden" name="{h(name)}" value="{h(val)}">'
def form(action,token,inner,cls=""): return f'<form class="{h(cls)}" method="post" action="{h(action)}">{hidden("csrf",token)}{inner}</form>'
def btn(label,cls=""): return f'<button class="{h(cls)}" type="submit">{h(label)}</button>'
def badge(state): return f'<span class="badge {h(state)}">{h(STATES[state])}</span>'
def inp(name,label,required=True,value="",typ="text",maxlen=100):
    return f'<label>{h(label)}<input name="{h(name)}" type="{h(typ)}" value="{h(value)}" maxlength="{maxlen}" {"required" if required else ""}></label>'
def area(name,label,value="",limit=4000,required=True):
    return f'<label>{h(label)}<textarea name="{h(name)}" maxlength="{limit}" {"required" if required else ""}>{h(value)}</textarea></label>'
def base(title,body,notice=""):
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{h(title)} · EnquiryRelay</title><link rel="stylesheet" href="/style.css"></head>
<body><header><div class="shell topbar"><a class="brand" href="/"><span class="mark">ER</span><span>EnquiryRelay<small>LOCAL INQUIRY DESK</small></span></a><nav>{nav("Overview","/")}{nav("Add inquiry","/intake")}{nav("Import CSV","/import")}<span class="local"><i></i> Offline by design</span></nav></div></header>
<main class="shell"><div role="status" class="notice">{h(notice)}</div>{body}</main><footer class="shell">EnquiryRelay v{h(core.VERSION)} <span>Local drafts only. No external messages are sent by this application.</span></footer></body></html>'''

def dashboard(c,token,filter_value,notice):
    d=core.digest(c)
    stat=d["counts"]
    cards=[("Needs review",stat["review"],"Review each exact draft","review"),("Scheduled",stat["queued"],"Approved, not yet prepared","queued"),("Local outbox",stat["outbox"],"Ready for manual delivery","outbox"),("Follow-ups due",stat["followup"],"Internal reminders only","followup")]
    tiles="".join(f'<a href="/?state={key}" class="metric"><div>{label}</div><strong>{n}</strong><small>{desc}</small></a>' for label,n,desc,key in cards)
    filters='<a class="filter'+(' active' if not filter_value else '')+'" href="/">All</a>'+''.join(f'<a class="filter{" active" if filter_value==k else ""}" href="/?state={k}">{h(v)} <b>{stat[k]}</b></a>' for k,v in STATES.items())
    leads=core.list_leads(c,filter_value)
    rows="".join(f'<tr><td><a class="leadname" href="/lead?id={r["id"]}">{h(r["name"])}</a><small>{h(r["source"])} · #{r["id"]}</small></td><td>{h(r["intent"].replace("_"," ").title())}<small>{h(r["owner"])}</small></td><td>{badge(r["state"])}</td><td>{h(r["created"].replace("T"," ")[:16])} UTC</td><td>{nav("Review →","/lead?id="+str(r["id"]))}</td></tr>' for r in leads)
    empty='<p class="empty">No inquiries here yet. Add one or import the synthetic example.</p>' if not rows else ""
    actions=form("/sample",token,btn("Load sample data","secondary"),"inline")+form("/tick",token,btn("Process due work","secondary"),"inline")
    nexts="".join(f'<li><span>#{x["lead_id"]} · {h(x["kind"])}</span><small>{h(x["due"].replace("T"," "))}</small></li>' for x in d["next_jobs"][:5]) or '<li>No scheduled tasks.</li>'
    body=f'''<section class="hero"><div><p class="eyebrow">YOUR INQUIRY PIPELINE</p><h1>Less chasing.<br>More follow-through.</h1><p>Capture an enquiry once, route it into a review queue, approve an exact draft and prepare it locally. Never send anything without a human.</p><div class="actions"><a class="primary" href="/intake">+ Add inquiry</a>{actions}</div></div><aside class="flow"><b>THE SAFE WORKFLOW</b><ol><li><strong>01</strong> Capture & deduplicate</li><li><strong>02</strong> Review & approve</li><li><strong>03</strong> Prepare local draft</li><li><strong>04</strong> Track manual follow-up</li></ol></aside></section>
<div class="metrics">{tiles}</div><section class="panel"><div class="sectionhead"><div><p class="eyebrow">WORK QUEUE</p><h2>Inquiries <span class="muted">{d["total"]}</span></h2></div><div class="actions">{nav("Export CSV","/report.csv")}{nav("Digest JSON","/digest.json")}</div></div><div class="filters">{filters}</div>{empty}<div class="tablewrap"><table><thead><tr><th>Contact</th><th>Intent / owner</th><th>Stage</th><th>Received</th><th></th></tr></thead><tbody>{rows}</tbody></table></div></section>
<section class="split"><div class="panel"><h2>Next scheduled work</h2><p>{d["due_jobs"]} due now · {d["failed_jobs"]} failed jobs. The browser server processes work every five seconds while running.</p><ul class="jobs">{nexts}</ul></div><div class="panel"><h2>Safety by default</h2><p>Missing permission or an explicit opt-out blocks reply preparation. Editing invalidates approval; restarting does not lose pending jobs. Manual send records schedule reminders, not emails.</p><p class="subtle">Data stays in your local SQLite file. Use on a trusted local machine only.</p></div></section>'''
    return base("Overview",body,notice)

def intake_page(token,notice):
    inner=inp("source","Source",value="manual",maxlen=50)+inp("external_id","Source event ID (optional)",False,maxlen=100)+inp("name","Contact name",maxlen=100)+inp("email","Email",typ="email",maxlen=254)+area("message","Their inquiry")+'''<label class="check"><input type="checkbox" name="reply_permission" value="yes"> I confirm this inquiry permits a reply (not marketing consent).</label>'''+btn("Capture inquiry")
    body='<div class="sectionhead"><div><p class="eyebrow">STEP 01</p><h1>Add inquiry</h1></div>'+nav("← Overview","/")+'</div><section class="panel narrow"><p>Record an inbound inquiry. Routing uses explainable rules and the generated draft needs review.</p>'+form("/intake",token,inner,"stack")+'</section>'
    return base("Add inquiry",body,notice)

def import_page(token,notice):
    inner=area("csv","Paste CSV content",limit=2_000_000)+btn("Validate and import")
    body=f'<div class="sectionhead"><div><p class="eyebrow">BATCH INTAKE</p><h1>Import CSV</h1></div>{nav("← Overview","/")}</div><section class="panel narrow"><p>Import up to 1,000 rows. All rows are validated before a single transaction; any invalid row or event-ID conflict rolls back the entire batch. Exact replays are skipped.</p><p>Required header:</p><code>{h(",".join(core.FIELDS))}</code><p>{nav("Download synthetic example","/sample.csv")}</p>{form("/import",token,inner,"stack")}</section>'
    return base("Import CSV",body,notice)

def lead_page(c,token,id,notice):
    r=core.lead(c,id); st=r["state"]; rev=r["revision"]; fields=hidden("id",id)+hidden("revision",rev)
    edit_html=""; approve_html=""; send_html=""
    if st in ("review","queued","failed"):
        edit_html=form("/edit",token,fields+inp("subject","Subject",value=r["subject"],maxlen=150)+area("draft","Draft",r["draft"],8000)+btn("Save new revision","secondary"),"stack")
    else:
        edit_html=f'<p class="subtle">Subject</p><p>{h(r["subject"])}</p><pre>{h(r["draft"] or "No draft")}</pre>'
    if st=="review":
        approve_html=form("/approve",token,fields+hidden("digest",core.version_digest(r))+
            '<label>Schedule (UTC, optional)<input type="datetime-local" name="due"></label><label class="check"><input type="checkbox" name="confirmed" value="yes" required> I reviewed the recipient, subject, body and permission. Prepare only a local draft.</label>'+btn("Approve exact revision"),"stack")
    if st=="queued":
        approve_html='<p class="notice static">Approved and queued. Saving a new revision cancels the existing approval.</p>'+form("/tick",token,btn("Process due work","secondary"),"")
    if st=="failed":
        approve_html='<p class="notice static">Worker failed after three attempts. Review the draft and save a new revision to retry safely.</p>'
    if st=="outbox":
        send_html='<div class="actions"><a class="primary" href="/draft.eml?id='+str(id)+'">Download approved .eml</a></div><p class="subtle">Open this unsent message in an email client, check the final message, then decide whether to send. Relay does not send it.</p>'+form("/sent",token,fields+inp("days","Remind me after (days)",value="2",typ="number",maxlen=2)+'<label class="check"><input type="checkbox" name="confirmed" required value="yes"> I personally sent the message outside this tool.</label>'+btn("Record manual send","secondary"),"stack")
    if st=="followup": send_html='<div class="notice static">An internal follow-up is due. Contact them yourself if appropriate; do not assume permission for marketing.</div>'
    close_html="" if st=="closed" else form("/close",token,fields+'<label class="check"><input type="checkbox" name="confirmed" value="yes" required> Close this inquiry and cancel pending work.</label>'+btn("Close inquiry","secondary"),"stack")
    audit=c.execute("SELECT * FROM audit WHERE lead_id=? ORDER BY id DESC",(id,)).fetchall()
    trail="".join(f'<li><b>{h(a["event"].replace("_"," ").title())}</b><small>{h(a["at"])}</small><p>{h(a["detail"])}</p></li>' for a in audit)
    if st=="blocked": approve_html='<div class="notice static">Reply preparation is blocked: no confirmed permission or explicit opt-out. Only closing is allowed.</div>'
    body=f'''<div class="sectionhead"><div><p class="eyebrow">INQUIRY #{id} · REVISION {rev}</p><h1>{h(r["name"])}</h1><p>{h(r["email"])} · {h(r["source"])} {badge(st)}</p></div>{nav("← Overview","/")}</div>
<div class="split detail"><div><section class="panel"><h2>Original inquiry</h2><pre>{h(r["message"])}</pre><div class="route"><b>{h(r["intent"].replace("_"," ").title())} → {h(r["owner"])}</b><p>{h(r["route_reason"])}</p><small>Reply permission: {"confirmed" if r["reply_permission"] else "not confirmed"}</small></div></section><section class="panel"><h2>Audit trail</h2><ul class="jobs audit">{trail}</ul></section></div><div><section class="panel"><h2>Review the reply</h2>{edit_html}{approve_html}{send_html}</section><section class="panel"><h2>Resolve</h2>{close_html or "<p>Inquiry is closed.</p>"}</section></div></div>'''
    return base("Inquiry",body,notice)

class LocalServer(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,db):
        self.db=db; self.token=secrets.token_urlsafe(32); self.stop_worker=threading.Event()
        super().__init__(address,Handler)

class Handler(BaseHTTPRequestHandler):
    server_version="EnquiryRelay/1.0"
    def log_message(self,format,*args): pass # inquiry IDs/PII not written to console access logs
    def allowed_host(self):
        port=self.server.server_port
        return self.headers.get("Host","").lower() in (f"127.0.0.1:{port}",f"localhost:{port}")
    def send_data(self,data,typ,code=200,filename=None):
        self.send_response(code)
        self.send_header("Content-Type",typ)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("X-Frame-Options","DENY")
        if filename: self.send_header("Content-Disposition",f'attachment; filename="{filename}"')
        self.end_headers(); self.wfile.write(data)
    def page(self,htmltext,code=200): self.send_data(htmltext.encode("utf-8"),"text/html; charset=utf-8",code)
    def fail(self,message,code=400):
        self.page(base("Error",'<div class="panel"><h1>Unable to complete that action</h1><p>'+h(message)+'</p>'+nav("← Overview","/")+'</div>'),code)
    def redirect(self,path,notice):
        sep="&" if "?" in path else "?"
        self.send_response(303); self.send_header("Location",path+sep+urlencode({"notice":notice}))
        self.send_header("Cache-Control","no-store"); self.end_headers()
    def do_GET(self):
        if not self.allowed_host(): return self.fail("This service accepts loopback Host headers only.",403)
        url=urlsplit(self.path); q=parse_qs(url.query); pick=lambda k,d="":q.get(k,[d])[0]
        notice=pick("notice")[:200]
        try:
            if url.path=="/style.css": return self.send_data((ROOT/"style.css").read_bytes(),"text/css; charset=utf-8")
            if url.path=="/sample.csv": return self.send_data(SAMPLE.read_bytes(),"text/csv; charset=utf-8",filename="sample.csv")
            c=core.db_open(self.server.db)
            if c is not None:
                try:
                    token=self.server.token
                    if url.path=="/": return self.page(dashboard(c,token,pick("state") or None,notice))
                    if url.path=="/intake": return self.page(intake_page(token,notice))
                    if url.path=="/import": return self.page(import_page(token,notice))
                    if url.path=="/lead": return self.page(lead_page(c,token,int(pick("id")),notice))
                    if url.path=="/report.csv": return self.send_data(core.export_csv(c),"text/csv; charset=utf-8",filename="inquiries.csv")
                    if url.path=="/digest.json": return self.send_data(json.dumps(core.digest(c),indent=2).encode(),"application/json",filename="digest.json")
                    if url.path=="/draft.eml": return self.send_data(core.eml_bytes(c,int(pick("id"))),"message/rfc822",filename="approved-draft.eml")
                    return self.fail("Page not found.",404)
                finally: c.close()
        except (ValueError,sqlite3.Error) as e: return self.fail(str(e) if isinstance(e,core.RelayError) else "Invalid request or database unavailable.")
    def do_POST(self):
        if not self.allowed_host(): return self.fail("Loopback only.",403)
        origin=self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{self.server.server_port}",f"http://localhost:{self.server.server_port}"):
            return self.fail("Cross-origin requests are not accepted.",403)
        if self.headers.get("Content-Type","").split(";")[0]!="application/x-www-form-urlencoded": return self.fail("Unsupported form encoding.",415)
        try:
            n=int(self.headers.get("Content-Length","-1"))
            if not 0<n<=6_100_000: return self.fail("Invalid form length.",413)
            data=parse_qs(self.rfile.read(n).decode("utf-8"),keep_blank_values=True,max_num_fields=24)
            if any(len(v)!=1 for v in data.values()): return self.fail("Duplicate form fields.")
            f={k:v[0] for k,v in data.items()}
            if not secrets.compare_digest(f.get("csrf",""),self.server.token): return self.fail("Invalid local request token.",403)
            path=urlsplit(self.path).path; dest="/"; msg="Done."
            c=core.db_open(self.server.db)
            try:
                if path=="/intake":
                    id,new=core.intake(c,{k:f.get(k,"no" if k=="reply_permission" else "") for k in core.FIELDS})
                    dest=f"/lead?id={id}"; msg="Inquiry captured." if new else "Exact replay skipped."
                elif path in ("/import","/sample"):
                    result=core.import_csv(c,SAMPLE.read_text(encoding="utf-8") if path=="/sample" else f.get("csv",""))
                    msg=f'{result["created"]} new; {result["duplicates"]} exact replays skipped.'
                elif path=="/tick":
                    result=core.tick(c); msg=f'{result["done"]} jobs processed; {result["retry"]} retries scheduled; {result["failed"]} failed.'
                elif path in ("/edit","/approve","/sent","/close"):
                    id=int(f["id"]); rev=int(f["revision"]); dest=f"/lead?id={id}"
                    if path=="/edit":
                        core.edit(c,id,rev,f["subject"],f["draft"]); msg="Draft revision saved. Review before approving."
                    else:
                        if f.get("confirmed")!="yes": raise core.RelayError("Explicit confirmation is required.")
                        if path=="/approve":
                            due=(f["due"]+":00Z") if f.get("due") else None
                            core.approve(c,id,rev,f["digest"],due); msg="Exact revision approved and scheduled. Nothing sent."
                        elif path=="/sent":
                            core.mark_sent(c,id,rev,int(f.get("days","2"))); msg="Manual send recorded; internal reminder scheduled."
                        else:
                            core.close(c,id,rev); msg="Closed and pending work cancelled."
                else: return self.fail("Page not found.",404)
            finally: c.close()
            return self.redirect(dest,msg)
        except (ValueError,KeyError,sqlite3.Error,UnicodeError) as e:
            return self.fail(str(e) if isinstance(e,core.RelayError) else "Invalid request or database unavailable.")

def worker(server):
    while not server.stop_worker.wait(5):
        try:
            c=core.db_open(server.db)
            try: core.tick(c)
            finally: c.close()
        except (sqlite3.Error,core.RelayError):
            # Database-wide errors are retried on next poll; report only generic diagnostic.
            print("Local queue temporarily unavailable; retrying.",file=sys.stderr)

def serve(db,port=8765):
    server=LocalServer(("127.0.0.1",port),db)
    t=threading.Thread(target=worker,args=(server,),daemon=True); t.start()
    print(f"EnquiryRelay running: http://127.0.0.1:{server.server_port}/",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.stop_worker.set();server.server_close();t.join(timeout=2)
