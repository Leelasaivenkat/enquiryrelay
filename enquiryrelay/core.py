"""EnquiryRelay: offline, approval-bound inquiry handling."""
from __future__ import annotations
import csv, email, hashlib, io, json, re, sqlite3, time
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from pathlib import Path
from contextlib import contextmanager

VERSION = "1.0.0"
FIELDS = ("source", "external_id", "name", "email", "message", "reply_permission")
MAX_ROWS = 1000
ROUTES = {
    "unclassified": ("Review", "Thank you for getting in touch. Could you share a little more about what you need so we can respond appropriately?"),
    "pricing": ("Sales", "Thank you for asking about pricing. Could you share the product or service you are interested in, plus your requirements? We will review and confirm the applicable options."),
    "booking": ("Scheduling", "Thank you for your booking enquiry. Could you confirm your preferred date, time zone and requirements? We will check the options before confirming availability."),
    "support": ("Support", "Thank you for reporting this. Could you share the affected product and a brief description of what happened? Please do not send passwords or payment card details."),
}
class RelayError(ValueError): pass
class Conflict(RelayError): pass

def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00","Z")

def stamp(value):
    if not isinstance(value,str): raise RelayError("Time must be an ISO timestamp with timezone.")
    try:
        d=datetime.fromisoformat(value.replace("Z","+00:00"))
        if d.tzinfo is None: raise ValueError()
        return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00","Z")
    except (ValueError,OverflowError): raise RelayError("Time must be an ISO timestamp with timezone.")

def plus(value, seconds):
    d=datetime.fromisoformat(stamp(value).replace("Z","+00:00"))
    return (d+timedelta(seconds=seconds)).isoformat().replace("+00:00","Z")

def sha(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def field(value,label,limit,required=True,multiline=False):
    if value is None: value=""
    if not isinstance(value,str): raise RelayError(f"{label} must be text.")
    value=value.strip()
    if required and not value: raise RelayError(f"{label} is required.")
    if len(value)>limit: raise RelayError(f"{label} exceeds {limit} characters.")
    if any(ord(c)<32 and (not multiline or c not in "\n\t\r") for c in value):
        raise RelayError(f"{label} contains invalid control characters.")
    return value

def normalize(record):
    if not isinstance(record,dict): raise RelayError("Expected an inquiry object.")
    unknown=set(record)-set(FIELDS)
    if unknown: raise RelayError("Unexpected columns: "+", ".join(sorted(str(x) for x in unknown)))
    source=field(record.get("source"),"source",50).casefold()
    external_id=field(record.get("external_id"),"external_id",100,False)
    name=field(record.get("name"),"name",100)
    address=field(record.get("email"),"email",254)
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_{}\`|~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",address):
        raise RelayError("Enter a single plain email address.")
    # Preserve case of local part; normalize only domain (SMTP local part may be case-sensitive).
    local,domain=address.rsplit("@",1)
    address=local+"@"+domain.casefold()
    message=field(record.get("message"),"message",4000,multiline=True)
    raw=record.get("reply_permission",False)
    if isinstance(raw,bool): allowed=raw
    elif isinstance(raw,str) and raw.strip().casefold() in ("yes","no","true","false","1","0",""):
        allowed=raw.strip().casefold() in ("yes","true","1")
    else: raise RelayError("reply_permission must be yes or no.")
    return {"source":source,"external_id":external_id,"name":name,"email":address,"message":message,"reply_permission":allowed}

def route(message):
    if re.search(r"\b(unsubscribe|do not contact|don't contact|stop contacting|remove me)\b",message,re.I):
        return "opt_out","Review","Explicit opt-out detected; no reply artifact can be approved."
    rules={"support":r"\b(refund|error|broken|problem|issue|fault|not working|cancellation)\b",
           "booking":r"\b(book|booking|appointment|schedule|availability|reservation|available)\b",
           "pricing":r"\b(price|pricing|cost|quote|quotation|rate|budget|fees)\b"}
    matches=[k for k,v in rules.items() if re.search(v,message,re.I)]
    key=matches[0] if len(matches)==1 else "unclassified"
    owner,body=ROUTES[key]
    reason="Matched a single route." if len(matches)==1 else ("Multiple intents; manual review." if matches else "No matching rule; manual review.")
    return key,owner,reason

def default_draft(rec,key):
    if key=="opt_out": return "", ""
    return "Re: your enquiry", "Hello "+rec["name"]+",\n\n"+ROUTES[key][1]+"\n\nThank you."

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 name TEXT NOT NULL, email TEXT NOT NULL, message TEXT NOT NULL, reply_permission INTEGER NOT NULL CHECK(reply_permission IN(0,1)),
 intent TEXT NOT NULL, owner TEXT NOT NULL, route_reason TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN('review','queued','outbox','sent','followup','closed','blocked','failed')),
 subject TEXT NOT NULL, draft TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
 created TEXT NOT NULL, updated TEXT NOT NULL, UNIQUE(source,fingerprint)
);
CREATE UNIQUE INDEX IF NOT EXISTS source_id ON leads(source,external_id) WHERE external_id<>'';
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), kind TEXT NOT NULL CHECK(kind IN('prepare','followup')),
 revision INTEGER NOT NULL, digest TEXT NOT NULL, due TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN('pending','done','failed','cancelled')),
 attempts INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', UNIQUE(lead_id,kind,revision)
);
CREATE INDEX IF NOT EXISTS due_jobs ON jobs(status,due);
CREATE TABLE IF NOT EXISTS outbox(
 id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), revision INTEGER NOT NULL, digest TEXT NOT NULL,
 recipient TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(lead_id,revision)
);
CREATE TABLE IF NOT EXISTS audit(
 id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), event TEXT NOT NULL, detail TEXT NOT NULL, at TEXT NOT NULL
);
PRAGMA user_version=1;
"""

def db_open(path):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    existed=p.exists()
    conn=sqlite3.connect(p,timeout=15,isolation_level=None)
    if not existed:
        try: p.chmod(0o600)
        except OSError: pass
    conn.row_factory=sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        version=conn.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0,1): raise RelayError("Database was created by an incompatible version.")
        conn.executescript(SCHEMA)
    except Exception:
        conn.close(); raise
    return conn

@contextmanager
def transaction(c):
    c.execute("BEGIN IMMEDIATE")
    try: yield
    except BaseException:
        c.rollback()
        raise
    else: c.commit()

def audit(c,lead_id,event,detail,now):
    c.execute("INSERT INTO audit(lead_id,event,detail,at) VALUES(?,?,?,?)",(lead_id,event,detail,now))

def lead(c,lead_id):
    row=c.execute("SELECT * FROM leads WHERE id=?",(lead_id,)).fetchone()
    if row is None: raise RelayError("Inquiry not found.")
    return row

def _insert(c,rec,now):
    # Compare fingerprint independent of external id. A new source event with a different ID
    # is allowed only if details differ; an exact retry becomes the existing record.
    fp=sha({k:v for k,v in rec.items() if k!="external_id"})
    existing=None
    if rec["external_id"]:
        existing=c.execute("SELECT * FROM leads WHERE source=? AND external_id=?",(rec["source"],rec["external_id"])).fetchone()
        if existing and existing["fingerprint"]!=fp: raise Conflict("Source event ID already exists with different content; no data overwritten.")
    if not existing:
        existing=c.execute("SELECT * FROM leads WHERE source=? AND fingerprint=?",(rec["source"],fp)).fetchone()
        # A nonempty *different* event identifier is a genuine distinct event conflict,
        # not a silently merged request.
        if existing and rec["external_id"] and existing["external_id"] and rec["external_id"]!=existing["external_id"]:
            raise Conflict("Identical content has a different source event ID; review before importing.")
    if existing:
        if rec['external_id'] and not existing['external_id']:
            c.execute('UPDATE leads SET external_id=? WHERE id=?',(rec['external_id'],existing['id']))
            audit(c,existing['id'],'source_id_bound','Existing exact duplicate associated with supplied event identifier.',now)
        return existing['id'],False
    key,owner,reason=route(rec["message"])
    state="blocked" if key=="opt_out" or not rec["reply_permission"] else "review"
    subj,body=default_draft(rec,key)
    cur=c.execute("""INSERT INTO leads(source,external_id,fingerprint,name,email,message,reply_permission,intent,owner,route_reason,state,subject,draft,created,updated)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec["source"],rec["external_id"],fp,rec["name"],rec["email"],rec["message"],int(rec["reply_permission"]),key,owner,reason,state,subj,body,now,now))
    audit(c,cur.lastrowid,"intake",reason if state=="review" else "Reply blocked: opt-out or no confirmed permission.",now)
    return cur.lastrowid,True

def intake(c,record,now=None):
    now=stamp(now or utc_now())
    rec=normalize(record)
    with transaction(c): return _insert(c,rec,now)

def import_csv(c,text,now=None):
    now=stamp(now or utc_now())
    if len(text.encode("utf-8"))>2_000_000: raise RelayError("CSV exceeds 2 MB.")
    try:
        r=csv.DictReader(io.StringIO(text.lstrip("\ufeff")),strict=True)
        if r.fieldnames is None or len(r.fieldnames)!=len(FIELDS) or set(r.fieldnames)!=set(FIELDS):
            raise RelayError("CSV header must contain exactly: "+", ".join(FIELDS))
        parsed=[]
        for n,row in enumerate(r,2):
            if len(parsed)>=MAX_ROWS: raise RelayError("CSV exceeds 1,000 rows.")
            try:
                if None in row or any(v is None for v in row.values()): raise RelayError("Wrong number of columns.")
                parsed.append((n,normalize(row)))
            except RelayError as e: raise RelayError(f"Row {n}: {e}")
    except csv.Error as e: raise RelayError("CSV parse error: "+str(e))
    created=duplicates=0
    with transaction(c):
        for n,rec in parsed:
            try: _,new=_insert(c,rec,now)
            except RelayError as e: raise RelayError(f"Row {n}: {e}")
            created+=int(new); duplicates+=int(not new)
    return {"created":created,"duplicates":duplicates,"total":len(parsed)}

def version_digest(row):
    return sha({"id":row["id"],"revision":row["revision"],"email":row["email"],"subject":row["subject"],"body":row["draft"]})

def require_revision(row,expected):
    if row["revision"]!=expected: raise Conflict("This revision is stale. Reload and review the current draft.")

def edit(c,lead_id,expected,subject,body,now=None):
    now=stamp(now or utc_now())
    subject=field(subject,"subject",150); body=field(body,"body",8000,multiline=True)
    with transaction(c):
        row=lead(c,lead_id); require_revision(row,expected)
        if row["state"] not in ("review","queued","failed"): raise Conflict("Only a pending draft can be edited.")
        c.execute("UPDATE jobs SET status='cancelled' WHERE lead_id=? AND status IN('pending','failed')",(lead_id,))
        c.execute("UPDATE leads SET subject=?,draft=?,revision=revision+1,state='review',updated=? WHERE id=?",(subject,body,now,lead_id))
        audit(c,lead_id,"edit","Draft revised; prior approval invalidated.",now)

def approve(c,lead_id,expected,digest,due=None,now=None):
    now=stamp(now or utc_now())
    due=stamp(due or now)
    if due>plus(now,30*86400): raise RelayError("Schedule no more than 30 days ahead.")
    with transaction(c):
        row=lead(c,lead_id); require_revision(row,expected)
        if row["state"]!="review" or not row["reply_permission"] or row["intent"]=="opt_out":
            raise Conflict("Inquiry is not eligible for approval.")
        if digest!=version_digest(row): raise Conflict("Approval preview changed; reload it.")
        c.execute("INSERT INTO jobs(lead_id,kind,revision,digest,due,status) VALUES(?,'prepare',?,?,?,'pending')",
                  (lead_id,expected,digest,due))
        c.execute("UPDATE leads SET state='queued',updated=? WHERE id=?",(now,lead_id))
        audit(c,lead_id,"approve",f"Exact revision {expected} approved for local outbox only.",now)

def close(c,lead_id,expected,now=None):
    now=stamp(now or utc_now())
    with transaction(c):
        row=lead(c,lead_id); require_revision(row,expected)
        if row["state"]=="closed": return
        c.execute("UPDATE jobs SET status='cancelled' WHERE lead_id=? AND status IN('pending','failed')",(lead_id,))
        c.execute("UPDATE leads SET state='closed',updated=? WHERE id=?",(now,lead_id))
        audit(c,lead_id,"close","Closed by operator. Pending work cancelled.",now)

def mark_sent(c,lead_id,expected,days=2,now=None):
    now=stamp(now or utc_now())
    if type(days) is not int or not 1<=days<=30: raise RelayError("Follow-up interval must be 1–30 days.")
    with transaction(c):
        row=lead(c,lead_id); require_revision(row,expected)
        if row["state"]!="outbox": raise Conflict("Only a prepared outbox draft can be marked manually sent.")
        c.execute("UPDATE leads SET state='sent',updated=? WHERE id=?",(now,lead_id))
        c.execute("INSERT INTO jobs(lead_id,kind,revision,digest,due,status) VALUES(?,'followup',?,?,?,'pending')",
            (lead_id,expected,version_digest(row),plus(now,days*86400)))
        audit(c,lead_id,"manual_sent","Operator recorded an external send. Relay did not send it.",now)

def process_job(c,j,now):
    row=lead(c,j["lead_id"])
    if j["revision"]!=row["revision"] or j["digest"]!=version_digest(row):
        c.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(j["id"],))
        audit(c,row["id"],"cancel","Stale approved payload; no action.",now)
        return "cancelled"
    if j["kind"]=="prepare":
        if row["state"]!="queued" or not row["reply_permission"] or row["intent"]=="opt_out":
            c.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(j["id"],))
            return "cancelled"
        c.execute("INSERT INTO outbox(lead_id,revision,digest,recipient,subject,body,created) VALUES(?,?,?,?,?,?,?)",
                  (row["id"],row["revision"],j["digest"],row["email"],row["subject"],row["draft"],now))
        c.execute("UPDATE leads SET state='outbox',updated=? WHERE id=?",(now,row["id"]))
        audit(c,row["id"],"outbox","Local draft prepared. Nothing sent.",now)
    elif j["kind"]=="followup":
        if row["state"]!="sent":
            c.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(j["id"],)); return "cancelled"
        c.execute("UPDATE leads SET state='followup',updated=? WHERE id=?",(now,row["id"]))
        audit(c,row["id"],"followup","Internal reminder due. Nothing sent.",now)
    c.execute("UPDATE jobs SET status='done',error='' WHERE id=?",(j["id"],))
    return "done"

def tick(c,now=None,limit=50,processor=process_job):
    now=stamp(now or utc_now())
    if type(limit) is not int or not 1<=limit<=100: raise RelayError("Tick limit must be 1–100.")
    counts={"done":0,"cancelled":0,"retry":0,"failed":0}
    with transaction(c):
        jobs=c.execute("SELECT * FROM jobs WHERE status='pending' AND due<=? ORDER BY due,id LIMIT ?",(now,limit)).fetchall()
        for j in jobs:
            c.execute("SAVEPOINT work")
            try:
                outcome=processor(c,j,now)
                if outcome not in ("done","cancelled"): raise RuntimeError("Unexpected worker outcome")
            except Exception as e:
                c.execute("ROLLBACK TO work"); c.execute("RELEASE work")
                attempts=j["attempts"]+1
                outcome="failed" if attempts>=3 else "retry"
                # Only exception class is persisted; avoid accidental private contact detail leakage.
                c.execute("UPDATE jobs SET attempts=?,status=?,error=?,due=? WHERE id=?",
                        (attempts,"failed" if outcome=="failed" else "pending",type(e).__name__,plus(now,60*(2**(attempts-1))),j["id"]))
                if outcome=="failed" and j["kind"]=="prepare":
                    c.execute("UPDATE leads SET state='failed',updated=? WHERE id=? AND state='queued' AND revision=?",(now,j["lead_id"],j["revision"]))
                audit(c,j["lead_id"],outcome,"Internal worker attempt failed; local work only.",now)
            else: c.execute("RELEASE work")
            counts[outcome]+=1
    return counts

def view_outbox(c,lead_id):
    row=lead(c,lead_id)
    if row["state"]!="outbox": raise Conflict("Only the current unsent approved draft can be downloaded.")
    out=c.execute("SELECT * FROM outbox WHERE lead_id=? AND revision=?",(lead_id,row["revision"])).fetchone()
    if not out or out["digest"]!=version_digest(row): raise Conflict("Approved output does not match current draft.")
    return out

def eml_bytes(c,lead_id):
    row=view_outbox(c,lead_id)
    message=EmailMessage()
    message["To"]=row["recipient"]; message["Subject"]=row["subject"]
    message["X-Unsent"]="1"; message.set_content(row["body"])
    return message.as_bytes()

def list_leads(c,state=None):
    if state and state not in ("review","queued","outbox","sent","followup","closed","blocked","failed"):
        raise RelayError("Unknown filter.")
    q="SELECT * FROM leads"; args=()
    if state: q+=" WHERE state=?"; args=(state,)
    return c.execute(q+" ORDER BY CASE state WHEN 'followup' THEN 0 WHEN 'review' THEN 1 WHEN 'failed' THEN 2 ELSE 3 END,id DESC",args).fetchall()

def digest(c,now=None):
    now=stamp(now or utc_now())
    counts={k:0 for k in ("review","queued","outbox","sent","followup","closed","blocked","failed")}
    counts.update({r["state"]:r["n"] for r in c.execute("SELECT state,count(*) AS n FROM leads GROUP BY state")})
    next_jobs=[dict(r) for r in c.execute("SELECT lead_id,kind,due,attempts FROM jobs WHERE status='pending' ORDER BY due,id LIMIT 20")]
    return {"generated_at":now,"total":sum(counts.values()),"counts":counts,"due_jobs":c.execute("SELECT count(*) FROM jobs WHERE status='pending' AND due<=?",(now,)).fetchone()[0],"next_jobs":next_jobs,"failed_jobs":c.execute("SELECT count(*) FROM jobs WHERE status='failed'").fetchone()[0]}

def safe_cell(v):
    if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")): return "'"+v
    return v

def export_csv(c):
    s=io.StringIO(newline="")
    cols=("id","created","source","external_id","name","email","intent","owner","state","reply_permission","revision","updated")
    w=csv.writer(s); w.writerow(cols)
    for r in list_leads(c): w.writerow([safe_cell(r[k]) for k in cols])
    return s.getvalue().encode("utf-8")
