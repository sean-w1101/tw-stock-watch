from playwright.sync_api import sync_playwright
import sys
d=sys.argv[1]
with sync_playwright() as p:
    b=p.chromium.launch(channel="msedge");pg=b.new_page(viewport={"width":430,"height":900},device_scale_factor=2)
    pg.goto("file:///"+d+"/index.html");pg.screenshot(path=d+"/preview.png",full_page=True);b.close()
