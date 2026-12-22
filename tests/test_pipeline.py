"""Offline tests for the piece pipeline: no SwarmUI, no game install, no third-party art needed."""
import base64
import functools
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import pipeline  # noqa: E402
from regions import REGIONS, TEMPLATE_SIZE  # noqa: E402

NON_LIMB = {r["part"] for r in REGIONS if r["role"] != "limb"}


@functools.lru_cache(maxsize=None)
def _blob(size=(256, 256), color=(200, 40, 40), box=(60, 50, 190, 210)):
    """A black-outlined coloured shape on a white canvas, like a model output."""
    k = 4                                            # supersample so the edge is antialiased like a real output
    im = Image.new("RGB", (size[0] * k, size[1] * k), "white")
    d = ImageDraw.Draw(im)
    d.ellipse([v * k for v in box], fill=color, outline=(0, 0, 0), width=6 * k)
    return im.resize(size, Image.LANCZOS)


def _template():
    """Synthetic template: opaque chrome with a transparent box per region and a marked limb art."""
    t = Image.new("RGBA", (TEMPLATE_SIZE, TEMPLATE_SIZE), (90, 30, 30, 255))
    d = ImageDraw.Draw(t)
    for r in REGIONS:
        x, y, w, h = r["rect"]
        d.rectangle([x, y, x + w - 1, y + h - 1], fill=(0, 0, 0, 0))
        d.line([x + 3, y + 3, x + w - 4, y + h - 4], fill=(255, 255, 255, 255), width=2)   # a "wireframe"
        if r["role"] == "limb":
            d.ellipse([x + 20, y + 20, x + w - 20, y + h - 20], fill=(40, 40, 40, 255))
    return t


def test_template_check_accepts_transparent_and_white_draw_boxes():
    """The official template has transparent draw boxes (it was rejected as 'failed validation')."""
    import engine

    with tempfile.TemporaryDirectory() as td:
        transparent = Path(td) / "official.png"
        _template().save(transparent)
        assert engine._valid_template(transparent)

        white = _template()
        d = ImageDraw.Draw(white)
        for r in REGIONS:
            x, y, w, h = r["rect"]
            d.rectangle([x, y, x + w - 1, y + h - 1], fill=(255, 255, 255, 255))
        white_path = Path(td) / "white.png"
        white.save(white_path)
        assert engine._valid_template(white_path)

        filled = Path(td) / "filled.png"
        Image.new("RGBA", (TEMPLATE_SIZE, TEMPLATE_SIZE), (90, 30, 30, 255)).save(filled)
        assert not engine._valid_template(filled)

        small = Path(td) / "small.png"
        _template().resize((1024, 1024)).save(small)
        assert not engine._valid_template(small)


def test_region_map_is_exact_grid():
    assert len(REGIONS) == 39
    assert len({r["part"] for r in REGIONS}) == 39 and len({r["rect"] for r in REGIONS}) == 39
    heads = [r["rect"] for r in REGIONS if r["role"] == "head"]
    assert len(heads) == 7 and all(rect[2:] == (234, 332) for rect in heads), heads
    for r in REGIONS:
        x, y, w, h = r["rect"]
        assert 0 <= x and 0 <= y and x + w <= TEMPLATE_SIZE and y + h <= TEMPLATE_SIZE, r


def test_specs_cover_every_non_limb_box():
    assert set(pipeline.ORDER) - {"bodyref"} == NON_LIMB
    assert set(pipeline.LAYOUT) >= NON_LIMB
    for part, (src, *_rest) in pipeline.XFORMS.items():
        assert pipeline.ORDER.index(src) < pipeline.ORDER.index(part), f"{part} derives from a later piece"
    for part in pipeline.USES_BODYREF:
        assert pipeline.ORDER.index("bodyref") < pipeline.ORDER.index(part)
    for part, (x0, y0, x1, y1) in pipeline.LAYOUT.items():
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, part


def test_cut_out_keeps_enclosed_white_and_has_no_white_fringe():
    im = _blob().copy()
    ImageDraw.Draw(im).ellipse((110, 100, 130, 120), fill="white")          # enclosed highlight
    a = np.asarray(pipeline.cut_out(im))
    assert a[0, 0, 3] == 0 and a[-1, -1, 3] == 0, "background must be transparent"
    assert a[120, 125, 3] == 255 and a[160, 125, 3] == 255, "subject must stay opaque"
    assert a[110, 120, 3] == 255, "enclosed white must stay opaque"
    edge = (a[..., 3] > 0) & (a[..., 3] < 255)
    assert edge.any() and a[edge][:, :3].max() < 60, "soft edge must be black, not a white halo"


def test_check_rejects_blank_collage_tall_and_wrong_colours():
    ok = pipeline.cut_out(_blob())
    assert pipeline.check(ok) == ""
    assert pipeline.check(pipeline.cut_out(Image.new("RGB", (256, 256), "white"))) == "blank"
    two = Image.new("RGB", (400, 200), "white")
    d = ImageDraw.Draw(two)
    d.ellipse((10, 40, 180, 170), fill=(20, 20, 200), outline=(0, 0, 0), width=5)
    d.ellipse((220, 40, 390, 170), fill=(20, 20, 200), outline=(0, 0, 0), width=5)
    assert pipeline.check(pipeline.cut_out(two)) == "several figures"
    tall = Image.new("RGB", (256, 256), "white")
    ImageDraw.Draw(tall).rectangle((100, 10, 150, 240), fill=(20, 20, 200), outline=(0, 0, 0), width=4)
    assert pipeline.check(pipeline.cut_out(tall), max_aspect=1.4) == "too tall for this piece"
    red, blue = _blob(color=(200, 40, 40)), _blob(color=(30, 60, 200))
    assert pipeline.check(ok, red, blue, min_sim=0.7) == "colours differ from the reference"
    assert pipeline.check(ok, red, red, min_sim=0.7) == ""


def test_palette_sim_orders_colours():
    red, blue = _blob(color=(200, 40, 40)), _blob(color=(30, 60, 200))
    assert pipeline.palette_sim(red, red) > 0.99
    assert pipeline.palette_sim(red, blue) < 0.3


def test_fit_lands_in_the_real_median_box_bottom_anchored_for_heads():
    sprite = pipeline.cut_out(_blob())
    for part in ("helm3", "pbod1", "bigbod2", "sword", "backoffb"):
        x, y, w, h = pipeline.BY_PART[part]["rect"]
        out = pipeline.fit(sprite, part)
        assert out.size == (w, h)
        bb = out.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
        x0, y0, x1, y1 = pipeline.LAYOUT[part]
        assert bb[0] >= x0 * w - 2 and bb[2] <= x1 * w + 2, (part, bb)
        assert bb[1] >= y0 * h - 2 and bb[3] <= y1 * h + 2, (part, bb)
    out = pipeline.fit(sprite, "helm3")
    bb = out.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
    assert abs(bb[3] - pipeline.LAYOUT["helm3"][3] * 332) <= 2, "heads sit on the real baseline"


def test_xform_squashes_and_rotates():
    s = pipeline.cut_out(_blob(box=(40, 90, 220, 170)))            # wide ellipse
    narrow = pipeline.xform(s, 0.25, 1, 0)
    assert narrow.width < s.getbbox()[2] * 0.4
    turned = pipeline.xform(s, 1, 1, 90)
    assert turned.height > turned.width * 0.9, "90 degrees must swap the long axis"


def test_head_slots_follow_the_template_and_chain_from_the_front_head():
    """Measured on real Workshop atlases: 1-3 almost frontal turning right, 4 profile right, 5 front, 6 bowed, 7 back."""
    spec = {p: pipeline.SPECS[p][2] for p in ("helm", "helm2", "helm3", "helm4", "helm5", "helm.A", "helm.B")}
    deg = [int(spec[p].split("about ")[1].split(" ")[0]) for p in ("helm", "helm2", "helm3")]
    assert deg == sorted(deg) and deg[0] < 20 and deg[2] <= 40, deg
    assert all("right" in spec[p] for p in ("helm", "helm2", "helm3", "helm4")) and "left" not in " ".join(spec.values())
    assert "profile" in spec["helm4"] and "front" in spec["helm5"] and "forward and down" in spec["helm.A"] and "behind" in spec["helm.B"]
    first = pipeline.ORDER.index("helm5")
    assert all(pipeline.ORDER.index(p) > first for p in pipeline.USES_FRONT)
    assert pipeline.ORDER.index("helm4") < pipeline.ORDER.index("helm"), "the profile defines the turn range"


def _head(width, h=240, w=240):
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).ellipse(((w - width) // 2, 20, (w + width) // 2, h - 20), fill=(200, 40, 40), outline=(0, 0, 0), width=4)
    return pipeline.clean(pipeline.cut_out(im))


def test_turn_choice_is_graded_between_front_and_profile():
    front, profile = _head(200), _head(110)            # a profile is narrower than the front head
    cands = [(_head(w), w) for w in (200, 185, 165, 145, 125)]
    picks = {k: pipeline.choose_turn(cands, front, profile, t)[1] for k, t in pipeline.TURN_TARGET.items()}
    assert picks["helm"] > picks["helm2"] > picks["helm3"], picks     # more turned = narrower here
    assert picks["helm"] >= 165 and picks["helm3"] <= 185, "slot 1 stays near the front"


def test_heads_are_scaled_to_the_same_area_whatever_their_shape():
    wide, narrow = _head(220), _head(120)
    area = pipeline.alpha_area(pipeline.fit(wide, "helm5"))
    for sprite in (wide, narrow):
        got = pipeline.alpha_area(pipeline.fit(sprite, "helm2", area))
        assert abs(got - area) / area < 0.12, (got, area)


def test_fourth_giant_lies_on_its_back_from_the_side_view():
    """Rotating the FRONT view would put the emblem sideways; the side view turned 90 degrees puts the chest up."""
    src, sx, sy, ang = pipeline.XFORMS["bigbod4"]
    assert src == "bigbod3" and ang == 90 and "side profile" in pipeline.SPECS["bigbod3"][2]
    sprite = pipeline.cut_out(_blob((300, 300), box=(80, 20, 220, 280)))      # tall upright torso
    lying = pipeline.xform(sprite, sx, sy, ang)
    assert lying.width > lying.height * 1.4, "a lying giant is a wide, low loaf"


def test_bowed_head_must_keep_the_characters_colours():
    assert pipeline.GATES["helm.A"][:2] == ("front", 0.55)
    front = _blob(color=(220, 180, 90))
    bald = _blob(color=(200, 40, 40))                      # a different character came back
    assert pipeline.check(pipeline.cut_out(bald), bald, front, 0.55) == "colours differ from the reference"
    assert pipeline.check(pipeline.cut_out(front), front, front, 0.55) == ""


def test_a_head_that_came_back_with_a_body_is_rejected():
    tall = Image.new("RGB", (240, 400), "white")
    d = ImageDraw.Draw(tall)
    d.ellipse((50, 10, 190, 150), fill=(220, 180, 90), outline=(0, 0, 0), width=4)       # the head
    d.rectangle((90, 150, 150, 390), fill=(30, 60, 160), outline=(0, 0, 0), width=4)     # body and legs
    assert pipeline.check(pipeline.cut_out(tall), max_aspect=pipeline.HEAD_ASPECT) == "too tall for this piece"
    assert pipeline.check(_head(150), max_aspect=pipeline.HEAD_ASPECT) == ""


def test_cover_fills_the_box():
    out = pipeline.cover(Image.new("RGB", (300, 600), (10, 20, 30)), (130, 130))
    assert out.size == (130, 130) and np.asarray(out)[..., 3].min() == 255


class FakeSwarm:
    """Stands in for SwarmUI: returns a coloured outlined blob; records every request."""

    def __init__(self):
        self.calls = []

    def list_models(self):
        return [pipeline.EDIT_MODELS["klein"], pipeline.ANIMA_MODEL]

    def render(self, prompt, w, h, model, steps, cfg, seed, negative="", images=None, controlnet=None, **kw):
        self.calls.append(dict(prompt=prompt, w=w, h=h, model=model, images=len(images or []), steps=steps,
                               cfg=cfg, sampler=kw.get("sampler", ""), scheduler=kw.get("scheduler", ""),
                               controlnet=controlnet is not None))
        color = (200, 40, 40) if "enlarged" not in prompt else (30, 90, 200)
        return _blob((w, h), color, (w // 5, h // 5, w * 4 // 5, h * 4 // 5))


class FakeJob:
    def __init__(self, d):
        self.job_dir, self.result, self.logs = Path(d), {}, []
        self.cancel = threading.Event()
        self.phase = self.current = ""
        self.rejects = {}
        self.done = self.total = 0

    def say(self, m):
        self.logs.append(m)


class FakeEngine:
    def __init__(self):
        self.swarm = FakeSwarm()


class SwarmHTTP(http.server.BaseHTTPRequestHandler):
    """A SwarmUI on a real socket: the API calls the app makes, and /View/ for the images it names."""

    log_message = lambda *a: None  # noqa: E731

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        call = self.path.rsplit("/", 1)[-1]
        out = {"GetNewSession": {"session_id": "s"}, "ListBackends": {"0": {"status": "running"}},
               "ListModels": {"files": [{"name": f"sub/{m}.safetensors"} for m in
                                        (pipeline.EDIT_MODELS["klein"], pipeline.ANIMA_MODEL)]}}.get(call, {})
        if call == "GenerateText2Image":
            w, h = body["width"], body["height"]
            color = (30, 90, 200) if "front view" in body["prompt"] and "enormous" in body["prompt"] else (200, 40, 40)
            self.server.calls.append(body)
            self.server.images.append(_blob((w, h), color, (w // 5, h // 5, w * 4 // 5, h * 4 // 5)))
            out = {"images": [f"View/local/raw/day one/{len(self.server.images) - 1}.png"]}
        self._send(json.dumps(out).encode(), "application/json")

    def do_GET(self):
        assert self.path.startswith("/View/local/raw/day%20one/"), self.path
        buf = io.BytesIO()
        self.server.images[int(Path(self.path).stem)].save(buf, "PNG", compress_level=1)
        self._send(buf.getvalue(), "image/png")


def test_make_paints_every_box_through_a_real_swarmui_socket():
    """The whole product from the command line: `--make` against an HTTP SwarmUI, no install folder in reach."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SwarmHTTP)
    srv.calls, srv.images = [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = _template()
    try:
        with tempfile.TemporaryDirectory() as d:
            data, tpl, out = Path(d, "PBP-Studio"), Path(d, "template.png"), Path(d, "out")
            data.mkdir()
            base.save(tpl)
            (data / "settings.json").write_text(json.dumps({
                "settings_version": 4, "swarm_url": f"http://127.0.0.1:{srv.server_port}",
                "swarm_root": str(Path(d, "not-installed")), "template_path": str(tpl)}))
            cmd = [sys.executable, str(Path(pipeline.__file__).with_name("server.py")), "--make", "a test knight",
                   "--name", "Sir Test", "--seed", "7", "--out", str(out), "--json"]
            env = {**os.environ, "LOCALAPPDATA": d}
            bad = subprocess.run([*cmd, "--magic", "Fyre"], env=env, capture_output=True, text=True, timeout=60)
            assert bad.returncode == 2 and "Fire" in json.loads(bad.stdout)["error"], bad
            assert not srv.calls, "a wrong magic must be refused before minutes of rendering"

            r = subprocess.run([*cmd, "--magic", "fire"], env=env, capture_output=True, text=True, timeout=300)
            assert r.returncode == 0 and r.stderr == "", (r.returncode, r.stdout, r.stderr)
            doc = json.loads(r.stdout)
            assert doc["ok"] and doc["seed"] == 7 and all(Path(doc[k]).is_file() for k in
                                                          ("painting", "xml", "pieces_sheet", "master")), doc
            assert "<magictype>5</magictype>" in Path(doc["xml"]).read_text(encoding="utf-8")
            a = np.asarray(Image.open(doc["painting"]))
    finally:
        srv.shutdown()
        srv.server_close()
    # the blue torso never matches the red clothing: it is kept, and the result says so
    assert doc["rejects"] == {"bigbod1": "colours differ from the reference"}, doc["rejects"]
    t = np.asarray(base)
    outside = np.ones(a.shape[:2], bool)
    for r in REGIONS:
        x, y, w, h = r["rect"]
        outside[y:y + h, x:x + w] = False
        box_a, box_t = a[y:y + h, x:x + w], t[y:y + h, x:x + w]
        if r["role"] == "limb":
            assert (box_a == box_t).all(), f"{r['part']}: limb art must stay the template's"
        else:
            assert (box_a[..., 3] > 40).any(), f"{r['part']}: box was not painted"
            if r["role"] not in ("hudicon", "banner"):       # these two are full-bleed art by design
                assert not (box_a[..., 3] == 255).all(), f"{r['part']}: art must not fill the whole box"
    assert (a[outside] == t[outside]).all(), "pixels outside the boxes must be untouched"
    design, pieces = srv.calls[1], srv.calls[2:]                 # call 0 is the readiness probe
    assert design["model"] == pipeline.ANIMA_MODEL and "promptimages" not in design
    assert (design["sampler"], design["scheduler"], design["cfgscale"], design["steps"]) == \
        ("er_sde", "simple", 4.0, 40), "the tuned Anima settings must apply when nothing else is set"
    assert {c["model"] for c in pieces} == {pipeline.EDIT_MODELS["klein"]}, "pieces must use the edit model"
    assert {c["steps"] for c in pieces} == {pipeline.EDIT_STEPS}
    # master alone, or master + torso for bodies and giants / + front head for the head angles
    assert {c["promptimages"].count("|") + 1 for c in pieces} == {1, 2}


def test_anima_backend_sends_a_controlnet_guide_per_piece():
    with tempfile.TemporaryDirectory() as d:
        eng, job = FakeEngine(), FakeJob(d)
        pipeline.run(eng, job, _template(), {"controlnet": True}, "a test knight", 7, "anima")
        piece_calls = eng.swarm.calls[1:]                            # call 0 is the master
        assert piece_calls and all(c["controlnet"] for c in piece_calls)
        assert all(c["model"] == pipeline.ANIMA_MODEL for c in eng.swarm.calls)


def test_missing_edit_model_gives_a_download_hint():
    class NoModels(FakeSwarm):
        def list_models(self):
            return [pipeline.ANIMA_MODEL]

    eng = FakeEngine()
    eng.swarm = NoModels()
    with tempfile.TemporaryDirectory() as d:
        try:
            pipeline.run(eng, FakeJob(d), _template(), {}, "x", 1, "klein")
        except RuntimeError as e:
            assert "huggingface.co/black-forest-labs" in str(e)
        else:
            raise AssertionError("a missing model must fail with the download hint")


def test_render_payload_uses_swarmui_parameter_ids():
    """Regression: the ControlNet guide went out as 'controlnetimage', which SwarmUI silently ignores."""
    import engine

    class Fake(engine.SwarmClient):
        sent = None

        def session(self):
            return "s"

        def _post(self, path, body, timeout=120):
            Fake.sent = body
            buf = io.BytesIO()
            Image.new("RGB", (4, 4)).save(buf, "PNG")
            return {"images": [{"data": base64.b64encode(buf.getvalue()).decode()}]}

    c = Fake()
    img = Image.new("RGB", (8, 8))
    c.render("p", 64, 64, "m", 8, 1.0, 5, images=[img, img], controlnet=img, controlnet_strength=0.8)
    body = Fake.sent
    assert body["controlnetimageinput"].startswith("data:image/png;base64,")
    assert "controlnetimage" not in body
    assert body["controlnetmodel"] == engine.CONTROLNET_MODEL and body["controlnetstrength"] == 0.8
    assert body["promptimages"].count("|") == 1 and body["promptimages"].startswith("data:image/png")
    c.render("p", 64, 64, "m", 8, 1.0, 5)
    assert "promptimages" not in Fake.sent and "controlnetmodel" not in Fake.sent


def test_cancel_stops_the_running_render_and_never_starts_another():
    import time

    import engine

    e = engine.Engine()
    started, stop, calls = threading.Event(), threading.Event(), []

    def render(*a, **kw):
        calls.append(kw)
        started.set()
        stop.wait(10)
        raise RuntimeError("Generation was interrupted")

    e.swarm.ensure_up = e.swarm.wait_ready = lambda **kw: True
    e.swarm.render = render
    e.swarm.interrupt = lambda other_sessions=True: other_sessions or stop.set()     # only this app's own render
    with tempfile.TemporaryDirectory() as d:
        old, engine.APP_DATA = engine.APP_DATA, Path(d)
        try:
            tpl = Path(d, "t.png")
            _template().save(tpl)
            e.settings = dict(e.settings, template_path=str(tpl))
            job = e.start_job({"design": "x", "output_dir": str(Path(d, "out"))})
            assert started.wait(20)
            e.cancel_job()
            t0 = time.monotonic()
            while job.state == "running" and time.monotonic() - t0 < 25:
                time.sleep(0.05)
            assert stop.is_set(), "cancel must interrupt this app's own running render, and no other"
            assert (job.state, len(calls)) == ("cancelled", 1), (job.state, job.error, len(calls))
            assert not Path(d, "out").exists(), "a cancelled run writes nothing"
        finally:
            engine.APP_DATA = old


def test_a_cancel_between_renders_starts_no_further_one():
    """The interrupt can miss: nothing is drawing, the picture still arrives, or it fails as an ordinary error."""
    def attempt(render_no, fails=False):
        with tempfile.TemporaryDirectory() as d:
            eng, job = FakeEngine(), FakeJob(d)
            draw, calls = eng.swarm.render, eng.swarm.calls

            def render(*a, **kw):
                img = draw(*a, **kw)
                if len(calls) == render_no:
                    job.cancel.set()
                    if fails:
                        raise RuntimeError("Generation was interrupted")
                return img

            eng.swarm.render = render
            try:
                pipeline.run(eng, job, _template(), {}, "x", 1, "klein")
            except pipeline.Cancelled:
                return len(calls), job.current
            raise AssertionError(f"a cancel during render {render_no} must stop the run")

    assert pipeline.ORDER[:3] == ["helm5", "helm4", "helm"] and "helm" in pipeline.TURN_TARGET
    assert attempt(1) == (1, ""), "after the master: no piece may be started"
    assert attempt(2, fails=True) == (2, "helm5"), "a failed try must not be drawn again"
    assert attempt(4) == (4, "helm"), "no further candidate for a turned head"


def test_when_every_attempt_fails_the_gate_the_closest_one_is_kept():
    """After 3 rejects the try closest to the torso reference (red) wins, not the first (blue)."""
    colors = [(30, 60, 200), (200, 40, 40), (30, 160, 60)]           # attempts 0, 1, 2 of bigbod1

    class Scripted(FakeSwarm):
        n = 0

        def render(self, prompt, w, h, model, steps, cfg, seed, negative="", images=None, controlnet=None, **kw):
            if "enlarged" in prompt and "front view" in prompt:      # bigbod1 only
                c = colors[Scripted.n % 3]
                Scripted.n += 1
                self.calls.append(dict(prompt=prompt, model=model, images=len(images or []), steps=steps))
                return _blob((w, h), c, (w // 5, h // 5, w * 4 // 5, h * 4 // 5))
            return super().render(prompt, w, h, model, steps, cfg, seed, negative, images, controlnet, **kw)

    real_check, real_order = pipeline.check, pipeline.ORDER
    pipeline.ORDER = ["bodyref", "bigbod1"]                          # the piece under test and its reference
    pipeline.check = lambda sprite, raw=None, ref=None, min_sim=0.0, max_aspect=0.0: (
        "colours differ from the reference" if min_sim == 0.70 else real_check(sprite, raw, ref, min_sim, max_aspect))
    try:
        with tempfile.TemporaryDirectory() as d:
            eng, job = FakeEngine(), FakeJob(d)
            eng.swarm = Scripted()
            canvas, _ = pipeline.run(eng, job, _template(), {}, "x", 3, "klein")
            assert "bigbod1" in job.rejects
    finally:
        pipeline.check, pipeline.ORDER = real_check, real_order
    x, y, w, h = pipeline.BY_PART["bigbod1"]["rect"]
    px = np.asarray(canvas)[y:y + h, x:x + w]
    rgb = px[px[..., 3] == 255][:, :3].astype(int)
    near = lambda c: (abs(rgb - np.array(c)).sum(1) < 40).any()
    assert near(colors[1]), "the attempt closest to the reference must be kept"
    assert not near(colors[0]), "the first try must not win"
