import csv, io, json, sqlite3, tempfile, threading, unittest, urllib.request, urllib.parse, urllib.error, re, email
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from enquiryrelay import core,web
NOW="2026-12-28T12:00:00Z"
def sample(**kw):
    return dict({"source":"web","external_id":"event-1","name":"Example Person","email":"hello@example.com","message":"Please share a price quote.","reply_permission":"yes"},**kw)
def csv_text(*rows):
    f=io.StringIO(); w=csv.DictWriter(f,fieldnames=core.FIELDS);w.writeheader();w.writerows(rows);return f.getvalue()

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.db=Path(self.t.name)/"relay.db";self.c=core.db_open(self.db)
    def tearDown(self):
        self.c.close(); self.t.cleanup()
    def add(self,**kw): return core.intake(self.c,sample(**kw),NOW)[0]
    def get(self,i): return core.lead(self.c,i)
    def approve(self,i,due=None):
        r=self.get(i);core.approve(self.c,i,r["revision"],core.version_digest(r),due,NOW)
    def test_routing(self):
        i=self.add();r=self.get(i)
        self.assertEqual((r["intent"],r["owner"],r["state"]),("pricing","Sales","review"))
        self.assertIn("requirements",r["draft"])
    def test_multiple_intents_review(self):
        i=self.add(message="Booking price");self.assertEqual(self.get(i)["intent"],"unclassified")
    def test_operational_support_route(self):
        i=self.add(message="A reporting error occurred.");self.assertEqual(self.get(i)["intent"],"support")
    def test_book_route(self):
        i=self.add(message="Appointment availability");self.assertEqual(self.get(i)["intent"],"booking")
    def test_opt_out_blocks(self):
        i=self.add(message="Please unsubscribe me");self.assertEqual(self.get(i)["state"],"blocked")
        with self.assertRaises(core.Conflict):self.approve(i)
    def test_no_permission_blocks(self):
        i=self.add(reply_permission="no");self.assertEqual(self.get(i)["state"],"blocked")
        with self.assertRaises(core.Conflict):self.approve(i)
    def test_invalid_fields(self):
        for changes in [{"email":"bad"},{"email":"one@example.com\nBcc:someone@example.net"},{"name":""},{"message":"x"*4001},{"source":"x"*51},{"reply_permission":"maybe"},{"name":"A\x00B"}]:
            with self.subTest(changes=changes):
                with self.assertRaises(core.RelayError):self.add(**changes)
    def test_duplicate_replay(self):
        i,new=core.intake(self.c,sample(),NOW);j,new2=core.intake(self.c,sample(),NOW);self.assertEqual((i,new,j,new2),(i,True,i,False))
        self.assertEqual(core.digest(self.c,NOW)["total"],1)
    def test_changed_event_rejected(self):
        self.add()
        with self.assertRaises(core.Conflict):self.add(message="new content")
        self.assertEqual(core.digest(self.c,NOW)["total"],1)
    def test_pending_identity_later_bound(self):
        i=self.add(external_id="");j,new=core.intake(self.c,sample(),NOW);self.assertEqual((i,False),(j,new))
        with self.assertRaises(core.Conflict):self.add(message="changed")
    def test_distinct_identical_ids_conflict(self):
        self.add()
        with self.assertRaises(core.Conflict):self.add(external_id="other")
    def test_csv_atomic_validation(self):
        with self.assertRaises(core.RelayError):core.import_csv(self.c,csv_text(sample(),sample(external_id="bad",email="bogus")),NOW)
        self.assertEqual(len(core.list_leads(self.c)),0)
    def test_csv_atomic_conflict(self):
        with self.assertRaises(core.RelayError):core.import_csv(self.c,csv_text(sample(),sample(message="different")),NOW)
        self.assertEqual(len(core.list_leads(self.c)),0)
    def test_csv_validation_header(self):
        with self.assertRaises(core.RelayError):core.import_csv(self.c,"bad,header\none,two",NOW)
    def test_csv_idempotence(self):
        src=csv_text(sample(),sample(external_id="two",message="book appointment"))
        self.assertEqual(core.import_csv(self.c,src,NOW)["created"],2)
        self.assertEqual(core.import_csv(self.c,src,NOW)["duplicates"],2)
    def test_csv_extra_value(self):
        with self.assertRaises(core.RelayError):core.import_csv(self.c,",".join(core.FIELDS)+"\na,b,c,d,e,yes,extra\n",NOW)
    def test_no_approval_no_outbox(self):
        i=self.add();self.assertEqual(core.tick(self.c,NOW)["done"],0)
        with self.assertRaises(core.Conflict):core.eml_bytes(self.c,i)
    def test_exact_approval(self):
        i=self.add()
        with self.assertRaises(core.Conflict):core.approve(self.c,i,1,"wrong",None,NOW)
        self.approve(i);self.assertEqual(self.get(i)["state"],"queued")
        self.assertEqual(core.tick(self.c,NOW)["done"],1)
        self.assertEqual(self.get(i)["state"],"outbox")
        m=email.message_from_bytes(core.eml_bytes(self.c,i));self.assertEqual(m["To"],"hello@example.com");self.assertEqual(m["X-Unsent"],"1")
        self.assertEqual(core.tick(self.c,NOW)["done"],0)
        self.assertEqual(self.c.execute("SELECT count(*) FROM outbox").fetchone()[0],1)
    def test_due_scheduling_and_restart(self):
        i=self.add();due=core.plus(NOW,3600);self.approve(i,due);self.assertEqual(core.tick(self.c,NOW)["done"],0);self.c.close();self.c=core.db_open(self.db)
        self.assertEqual(core.tick(self.c,due)["done"],1)
    def test_stale_edit_invalidates_approval(self):
        i=self.add();old=core.version_digest(self.get(i));self.approve(i);core.edit(self.c,i,1,"New subject","New body",NOW)
        self.assertEqual(self.get(i)["revision"],2);self.assertEqual(core.tick(self.c,NOW)["done"],0)
        with self.assertRaises(core.Conflict):core.approve(self.c,i,1,old,None,NOW)
        self.approve(i);core.tick(self.c,NOW);self.assertIn(b"New subject",core.eml_bytes(self.c,i))
    def test_edit_headers_rejected(self):
        i=self.add()
        with self.assertRaises(core.RelayError):core.edit(self.c,i,1,"Subject\nBcc: another@example.com","Body",NOW)
    def test_close_cancels_future(self):
        i=self.add();self.approve(i,core.plus(NOW,30));core.close(self.c,i,1,NOW);self.assertEqual(core.tick(self.c,core.plus(NOW,60))["done"],0)
        self.assertEqual(self.get(i)["state"],"closed")
    def test_followup_only_after_manual_send(self):
        i=self.add();self.approve(i);core.tick(self.c,NOW)
        self.assertEqual(core.digest(self.c,NOW)["next_jobs"],[])
        core.mark_sent(self.c,i,1,2,NOW);self.assertEqual(self.get(i)["state"],"sent")
        self.assertEqual(core.tick(self.c,core.plus(NOW,86400))["done"],0)
        self.assertEqual(core.tick(self.c,core.plus(NOW,172800))["done"],1);self.assertEqual(self.get(i)["state"],"followup")
        with self.assertRaises(core.Conflict):core.mark_sent(self.c,i,1,2,NOW)
    def test_cancel_after_manual_send(self):
        i=self.add();self.approve(i);core.tick(self.c,NOW);core.mark_sent(self.c,i,1,1,NOW)
        core.close(self.c,i,1,NOW);self.assertEqual(core.tick(self.c,core.plus(NOW,86400))["done"],0)
    def test_retry_rollback_and_recover(self):
        i=self.add();self.approve(i)
        def fail_after_work(c,j,now):
            core.process_job(c,j,now);raise RuntimeError("Injected test failure")
        self.assertEqual(core.tick(self.c,NOW,processor=fail_after_work)["retry"],1)
        self.assertEqual(self.get(i)["state"],"queued")
        self.assertEqual(self.c.execute("SELECT count(*) FROM outbox").fetchone()[0],0)
        self.assertEqual(core.tick(self.c,NOW)["done"],0);self.assertEqual(core.tick(self.c,core.plus(NOW,60))["done"],1)
    def test_three_failed_attempts(self):
        i=self.add();self.approve(i)
        def fail(*a):raise RuntimeError("Test failure")
        for t in [NOW,core.plus(NOW,60),core.plus(NOW,180)]:res=core.tick(self.c,t,processor=fail)
        self.assertEqual(res["failed"],1);self.assertEqual(self.get(i)["state"],"failed");self.assertEqual(core.digest(self.c,NOW)["failed_jobs"],1)
        core.edit(self.c,i,1,"Revised","A new draft",NOW);self.approve(i);self.assertEqual(core.tick(self.c,NOW)["done"],1)
    def test_export_formula_guard(self):
        i=self.add(name="=2+2",external_id="@source");out=core.export_csv(self.c).decode()
        self.assertIn("'=2+2",out);self.assertIn("'@source",out)
    def test_concurrent_ticks_single_artifact(self):
        i=self.add();self.approve(i)
        def run(_):
            c=core.db_open(self.db)
            try:return core.tick(c,NOW)["done"]
            finally:c.close()
        with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(run,range(4)))
        self.assertEqual(sum(results),1)
        self.assertEqual(self.c.execute("SELECT count(*) FROM outbox").fetchone()[0],1)
    def test_concurrent_intake_single_record(self):
        def run(_):
            c=core.db_open(self.db)
            try:return core.intake(c,sample(),NOW)[1]
            finally:c.close()
        with ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(run,range(4)))
        self.assertEqual(sum(results),1)
        self.assertEqual(core.digest(self.c,NOW)["total"],1)
    def test_invalid_time_and_max_window(self):
        i=self.add()
        with self.assertRaises(core.RelayError):self.approve(i,"2026-12-28T12:00:00")
        with self.assertRaises(core.RelayError):self.approve(i,core.plus(NOW,31*86400))

class WebTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.db=Path(self.t.name)/"web.db";self.server=web.LocalServer(("127.0.0.1",0),self.db);self.url=f"http://127.0.0.1:{self.server.server_port}"
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.t.cleanup()
    def get(self,path,headers=None): return urllib.request.urlopen(urllib.request.Request(self.url+path,headers=headers or {}),timeout=5)
    def post(self,path,data,headers=None):
        return urllib.request.urlopen(urllib.request.Request(self.url+path,data=urllib.parse.urlencode(data).encode(),headers=headers or {}),timeout=5)
    def test_browser_flow(self):
        with self.get("/intake") as resp:
            page=resp.read().decode();token=re.search(r'name="csrf" value="([^"]+)"',page).group(1)
            self.assertIn("frame-ancestors 'none'",resp.headers["Content-Security-Policy"])
        with self.post("/intake",{"csrf":token,**sample(name="A <script>alert(1)</script>")}) as resp:
            page=resp.read().decode()
        self.assertIn("A &lt;script&gt;",page);self.assertNotIn("<script>alert",page)
        digest=re.search(r'name="digest" value="([^"]+)"',page).group(1)
        self.post("/approve",{"csrf":token,"id":"1","revision":"1","digest":digest,"confirmed":"yes"}).close()
        self.post("/tick",{"csrf":token}).close()
        self.assertIn(b"X-Unsent: 1",self.get("/draft.eml?id=1").read())
        self.post("/sent",{"csrf":token,"id":"1","revision":"1","days":"2","confirmed":"yes"}).close()
        report=json.loads(self.get("/digest.json").read())
        self.assertEqual(report["counts"]["sent"],1)
    def test_csrf(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.post("/sample",{"csrf":"incorrect"})
        self.assertEqual(e.exception.code,403)
    def test_cross_origin(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.post("/sample",{"csrf":self.server.token},{"Origin":"http://malicious.example"})
        self.assertEqual(e.exception.code,403)
    def test_host_header(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.get("/",{"Host":"bad.example"})
        self.assertEqual(e.exception.code,403)
    def test_get_never_imports(self):
        with self.assertRaises(urllib.error.HTTPError):self.get("/sample")
        self.assertEqual(json.loads(self.get("/digest.json").read())["total"],0)
    def test_csv_import_and_export(self):
        self.post("/sample",{"csrf":self.server.token}).close()
        self.post("/sample",{"csrf":self.server.token}).close()
        d=json.loads(self.get("/digest.json").read())
        self.assertEqual(d["total"],6);self.assertEqual(d["counts"]["blocked"],2)
        self.assertIn(b"Maya Example",self.get("/report.csv").read())
