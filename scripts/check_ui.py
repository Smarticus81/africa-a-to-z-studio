"""Repeatable browser check against an isolated temporary local studio."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from tests.test_pipeline import test_signal


def main():
    with socket.socket() as sock, socket.socket() as vite:
        sock.bind(('127.0.0.1',0))
        vite.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
        web_port=vite.getsockname()[1]
    screenshots=ROOT/'test-results'
    screenshots.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        env={**os.environ,'STUDIO_DATA':directory}
        log=(screenshots/'ui-server.log').open('w')
        server=subprocess.Popen([sys.executable,'run.py','--port',str(port)],cwd=ROOT,env=env,stdout=log,stderr=log)
        base=f'http://127.0.0.1:{web_port}'
        ui=subprocess.Popen(['node','node_modules/vite/bin/vite.js','--host','127.0.0.1','--port',str(web_port),'--strictPort'],cwd=ROOT,env={**env,'STUDIO_DEV_PORT':str(port)},stdout=log,stderr=log)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(base+'/api/health',timeout=1); break
                except Exception:
                    time.sleep(.1)
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
                page=browser.new_page(viewport={'width':1440,'height':1050},device_scale_factor=1)
                errors=[]; external=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                def network(route):
                    if not route.request.url.startswith(base):
                        external.append(route.request.url)
                        route.abort()
                    else:
                        route.continue_()
                page.route('**/*',network)
                page.goto(base+"/roughcut.html")
                expect(page.get_by_role('heading',name='Two ways to say hello')).to_be_visible()
                expect(page.locator('.stage')).to_be_visible()
                page.locator('.stage').evaluate('(img)=>img.decode()')
                page.screenshot(path=str(screenshots/'storyboard-desktop.png'),full_page=True)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.locator('.shot-card').filter(has_text='Your turn').click()
                expect(page.locator('.detail-row').filter(has_text='Protected hold')).to_contain_text('5s')
                page.get_by_role('button',name='Play storyboard',exact=True).click()
                page.wait_for_timeout(300)
                page.get_by_role('button',name='Pause storyboard',exact=True).click()
                page.set_viewport_size({'width':390,'height':844})
                page.screenshot(path=str(screenshots/'storyboard-mobile.png'),full_page=True)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.set_viewport_size({'width':1440,'height':1050})
                page.get_by_role('button',name='Script',exact=True).click()
                script='''@episode BROWSER-TEST | Browser verification | 4
@cast test | Test role
@shot S01 | presenter | missing-art | 2 | 0 | First browser test card.
L01 | test | en | Test recording.
@shot S02 | quiz | missing-question | 2 | 0 | Second browser test card.
L02 | test | en | Draft caption.
'''
                page.get_by_role('textbox',name='Episode script').fill(script)
                page.get_by_role('button',name='Review changes',exact=True).click()
                expect(page.locator('.diff-list')).to_contain_text('BROWSER-TEST')
                page.get_by_role('button',name='Apply new revision',exact=True).click()
                expect(page.get_by_role('heading',name='Browser verification',exact=True)).to_be_visible()
                page.get_by_role('button',name='Casting & takes').click()
                audio=Path(directory)/'technical-test-signal.wav';test_signal(audio,.5)
                page.get_by_label('Import audio for L01',exact=True).set_input_files(str(audio))
                expect(page.locator('.voice-card').first).to_contain_text('Take selected')
                expect(page.locator('.voice-card').first.locator('audio')).to_be_visible()
                page.locator('.voice-card').first.get_by_text('Trim selection',exact=False).click()
                page.locator('.voice-card').first.get_by_label('Start sample').fill('4800')
                page.locator('.voice-card').first.get_by_role('button',name='Apply trim').click()
                expect(page.get_by_role('button',name='Build preview',exact=True)).to_be_enabled()
                page.get_by_role('button',name='Build preview',exact=True).click()
                page.get_by_role('button',name='Review & export',exact=True).click()
                expect(page.get_by_text('Draft preview ready',exact=True)).to_be_visible(timeout=60000)
                expect(page.locator('video')).to_be_visible()
                assert page.locator('video').evaluate('(v)=>new Promise((resolve,reject)=>{v.onloadedmetadata=()=>resolve(v.duration);v.onerror=reject;if(v.readyState>=1)resolve(v.duration)})')==4
                page.locator('video').evaluate('(v)=>{v.muted=true;return v.play()}')
                page.wait_for_function('document.querySelector("video").currentTime > 0.2')
                page.locator('video').evaluate('(v)=>v.pause()')
                page.get_by_role('button',name='Check final release',exact=True).click()
                expect(page.get_by_role('alert')).to_contain_text('Final release is blocked')
                page.screenshot(path=str(screenshots/'review-desktop.png'),full_page=True)
                assert not errors,errors
                assert not external,external
                print('PASS: desktop/mobile layout, script diff/import, shot navigation/playback, audio import/trim, real rendered video, and final-release blocking. No external browser requests or JavaScript errors.')
                browser.close()
        finally:
            ui.terminate()
            ui.wait(timeout=10)
            server.terminate()
            try:server.wait(timeout=15)
            except subprocess.TimeoutExpired:server.kill()
            log.close()


if __name__=='__main__':
    main()
