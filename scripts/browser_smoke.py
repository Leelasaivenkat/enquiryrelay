"""Optional real-Chromium visual smoke. Requires playwright and a local Chromium path.
Usage: python -m scripts.browser_smoke
Uses only a temporary synthetic database and loopback HTTP.
"""
from __future__ import annotations
import os, tempfile, threading, re
from pathlib import Path
from playwright.sync_api import sync_playwright
from enquiryrelay import core,web
def run():
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/"smoke.sqlite3"; c=core.db_open(db)
        try: core.import_csv(c,web.SAMPLE.read_text(encoding="utf-8"))
        finally:c.close()
        server=web.LocalServer(("127.0.0.1",0),db)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        url=f"http://127.0.0.1:{server.server_port}"
        try:
            with sync_playwright() as p:
                executable_path=os.environ.get("CHROMIUM_PATH")
                if not executable_path:
                    import shutil
                    executable_path=shutil.which("chromium") or shutil.which("google-chrome")
                browser=p.chromium.launch(executable_path=executable_path,headless=True)
                page=browser.new_page(viewport={"width":1440,"height":1000},device_scale_factor=1)
                network=[];page.on("request",lambda request:network.append(request.url))
                errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(url);page.get_by_role("heading",name="Less chasing. More follow-through.").wait_for()
                assert page.get_by_role("row").count()==7
                page.screenshot(path="docs/overview.png",full_page=True)
                page.get_by_role("link",name="Maya Example").click()
                page.get_by_role("heading",name="Review the reply").wait_for()
                page.screenshot(path="docs/review.png",full_page=True)
                page.get_by_label("Subject").fill("Pricing details – review needed")
                page.get_by_label("Draft",exact=True).fill("Hello Maya, please tell us which package you mean so we can confirm the options.")
                page.get_by_role("button",name="Save new revision").click()
                assert "Draft revision saved." in page.get_by_role("status").inner_text()
                page.get_by_role("checkbox",name=re.compile("I reviewed the recipient")).check()
                page.get_by_role("button",name="Approve exact revision").click()
                page.get_by_role("button",name="Process due work").click()
                page.get_by_role("link",name="Maya Example").click()
                with page.expect_download() as info: page.get_by_role("link",name="Download approved .eml").click()
                download=info.value
                path=Path(tmp)/"approved.eml";download.save_as(path)
                assert b"X-Unsent: 1" in path.read_bytes()
                page.get_by_role("checkbox",name=re.compile("I personally sent")).check()
                page.get_by_role("button",name="Record manual send").click()
                assert "Manual send recorded" in page.get_by_role("status").inner_text()
                page.get_by_role("checkbox",name=re.compile("Close this inquiry")).check()
                page.get_by_role("button",name="Close inquiry").click()
                assert page.get_by_text("Closed",exact=True).count()>=1
                page.goto(url);page.get_by_role("link",name="Maya Example").wait_for()
                assert "Closed" in page.locator("tr").filter(has_text="Maya Example").inner_text()
                page.get_by_role("link",name="Ravi Example").click()
                assert page.get_by_role("button",name="Approve exact revision").count()==0
                page.set_viewport_size({"width":390,"height":844});page.goto(url)
                page.get_by_role("heading",name="Less chasing. More follow-through.").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path="docs/mobile.png",full_page=True)
                assert not errors,errors
                assert all(u.startswith(url) for u in network),network
                browser.close()
                print("Chromium: desktop and mobile rendered, real edit/approve/process/download/manual-send/close passed; blocked inquiry not approvable, no external requests, no JS errors.")
        finally:
            server.shutdown();server.server_close();thread.join()
if __name__=="__main__":run()
