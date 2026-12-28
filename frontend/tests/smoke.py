"""Offline browser checks for a built frontend. Requires Playwright and Chromium."""
import base64
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

DIST = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "dist"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
MOCK = """
localStorage.setItem('productLine', 'Athena2')
window.WebSocket = class {
  constructor() { window.socket = this; queueMicrotask(() => this.onopen?.()) }
  send() { this.emit('subscribed', {}) }
  emit(type, data) { this.onmessage({data: JSON.stringify({type, data})}) }
  close() { this.closed = true; this.onclose?.() }
}
window.peers = []
window.RTCPeerConnection = class extends EventTarget {
  constructor() { super(); peers.push(this); this.iceGatheringState = 'complete' }
  addTransceiver() {}
  async createOffer() { return {sdp: 'offer'} }
  async setLocalDescription(o) { this.localDescription = o }
  async setRemoteDescription() {
    if (window.holdIce) {
      this.ontrack({streams: [new MediaStream()]})
      this.earlyTrack = true
      return
    }
    this.iceConnectionState = 'connected'
    this.oniceconnectionstatechange()
    this.ontrack({streams: [new MediaStream()]})
  }
  close() { this.closed = true }
}
"""


def main():
    errors, answers = [], []
    interaction = {"request_id": "a", "step_name": "sn", "message": "输入编号",
                   "dialog_type": "input", "timeout": 60}
    clusters = [{"cluster_id": "aging", "test_type": "sm13_aging_test", "status": "interrupted"},
                {"cluster_id": "iface", "test_type": "se9_interface_test", "status": "interrupted"}]

    def serve(route):
        url = urlsplit(route.request.url)
        assert url.hostname == "product.test"
        path = url.path.removeprefix("/api/v1")
        query = parse_qs(url.query)
        if not url.path.startswith("/api/"):
            return route.fulfill(path=DIST / (path.lstrip("/") or "index.html"))
        if path.endswith("/image"):
            return route.fulfill(body=PNG, content_type="image/png")
        if "/webrtc/whep/" in path:
            return route.fulfill(body="answer", content_type="application/sdp")
        data = {}
        if path == "/tests/demo":
            data = {"test_id": "demo", "test_type": "sample", "status": "running",
                    "total_steps": 5, "pending_interaction": interaction, "steps": []}
        elif path == "/tests/demo/interact":
            answers.append(route.request.post_data_json)
        elif path == "/results":
            data = {"total": 55, "items": [{"test_id": "page-" + query["page"][0]}]}
        elif path == "/captures":
            items = [{"id": i, "sn": "same", "captured_at": "2026-01-02" if i > 2 else None,
                      "image_url": f"/api/v1/captures/{i}/image", "side": "back" if i == 4 else "front"}
                     for i in range(5, 0, -1)]
            data = {"total": len(items), "items": items}
        elif path == "/tests/cluster":
            data = {"clusters": clusters}
        elif path == "/tests/cluster/aging":
            data = {**clusters[0], "nodes": [], "summary": {"total": 1, "completed": 0}}
        elif path == "/camera/webrtc/config":
            data = {"cams": ["front", "back", "screen"]}
        elif path == "/camera/status":
            data = {"cameras": [{"name": "front", "source_ok": True}]}
        route.fulfill(json=data)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", serve)
        page.add_init_script(MOCK)
        page.set_default_timeout(6000)
        page.goto("http://product.test/#/test-run/demo")
        dialog = page.locator(".interact-dialog")
        dialog.locator("input").fill("ABC")
        dialog.get_by_text("提交", exact=True).click()
        expect(dialog).not_to_be_visible()
        assert answers == [{"action": "input", "request_id": "a", "value": "ABC"}]
        page.evaluate("""() => {
          for (let i = 0; i < 610; i++)
            socket.emit('log', {level:'INFO', message:'line-' + i, timestamp:'2026-01-02'})
          socket.emit('step_update', {step_index:3, result:'running', step_name:'hdmi'})
          socket.emit('step_update', {step_index:0, result:'pass', step_name:'sn'})
          socket.emit('interaction', {step_name:'hdmi', request_id:'b', message:'检查画面'})
        }""")
        expect(page.locator(".log-line")).to_have_count(500)
        expect(page.locator(".log-msg").last).to_have_text("line-609")
        expect(page.locator(".progress-text")).to_have_text("4 / 5")
        expect(dialog.get_by_text("检查画面")).to_be_visible()
        page.evaluate("socket.emit('status_change', {new:'completed'})")
        expect(dialog).not_to_be_visible()
        expect(page.locator(".run-actions button")).to_have_count(0)
        print("PASS pending input, 610 logs, late interaction, parallel progress and terminal state")

        page.goto("http://product.test/#/results")
        expect(page.get_by_text("page-1", exact=True)).to_be_visible()
        page.locator(".el-pagination .btn-next").click()
        expect(page.get_by_text("page-2", exact=True)).to_be_visible()
        assert page.evaluate("socket.closed")
        print("PASS pagination and WebSocket teardown")

        page.goto("http://product.test/#/sn-captures")
        expect(page.locator(".cap-card")).to_have_count(4)
        page.locator(".cap-card").first.locator(".side-col").last.locator("img").click()
        expect(page.locator(".el-image-viewer__img:visible")).to_have_attribute("src", "/api/v1/captures/4/image")
        page.keyboard.press("Escape")
        print("PASS repeated captures and back preview")

        page.goto("http://product.test/#/camera-preview")
        page.wait_for_function("peers.length === 3 && document.querySelectorAll('video').length === 3")
        page.locator("video").last.click()
        page.wait_for_function("document.fullscreenElement?.tagName === 'VIDEO'")
        page.evaluate("document.exitFullscreen()")
        page.goto("http://product.test/#/cluster-aging")
        expect(page.locator(".cluster-card-header")).to_have_count(1)
        expect(page.get_by_text("恢复监控", exact=True)).to_be_visible()
        assert page.evaluate("peers.every(pc => pc.closed)")
        print("PASS three camera streams, fullscreen, peer teardown and aging-only cluster list")

        # A delayed connect that survives unmount would open new peers after leaving the page.
        page.clock.install()
        page.goto("http://product.test/#/camera-preview")
        expect(page.locator("video")).to_have_count(3)
        page.goto("http://product.test/#/cluster-aging")
        expect(page.locator(".cluster-card-header")).to_have_count(1)
        page.clock.fast_forward(5000)
        assert page.evaluate("peers.length") == 3
        print("PASS cancelled delayed camera opens and deduplicated keep-alive cards")

        # Browsers may dispatch track while the ICE transport is still negotiating.
        page.evaluate("window.holdIce = true")
        page.goto("http://product.test/#/camera-preview")
        for attempt in range(1, 4):
            page.wait_for_function("n => peers.filter(p => p.earlyTrack).length === n", arg=3 * attempt)
            expect(page.get_by_text("WebRTC 连接中...", exact=True)).to_be_visible()
            page.clock.fast_forward(16000)
            assert page.evaluate("peers.every(pc => pc.closed)")
            page.clock.fast_forward(3500)
        expect(page.locator(".ph-main")).to_have_text("板子未连接")
        assert page.evaluate("peers.length") == 12
        print("PASS early tracks do not mask ICE timeout, retries stop after three attempts")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
