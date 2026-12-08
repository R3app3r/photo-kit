// Runs photo_kit.py in Pyodide (Python compiled to WebAssembly), off the page's main thread.
// Photos are written to Pyodide's in-memory file system; nothing is uploaded anywhere.
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

const PACKAGES = ["numpy", "opencv-python", "pillow", "fonttools", "brotli"];
// Card text needs a font with accented letters (Pillow's own has ASCII only). photo_kit.py looks for Noto Sans
// in the usual font folders, so it goes into one of them. Pinned to one commit of the Noto project's site.
const NOTO = "https://cdn.jsdelivr.net/gh/notofonts/notofonts.github.io@265bd13935d6ceead9fd47043e435612dccb7efa/fonts/NotoSans/hinted/ttf/";
const NOTO_FILES = ["NotoSans-Regular.ttf", "NotoSans-SemiBold.ttf"];
let heifLoaded = false;

const GLUE = `
import io, json, os, shutil, sys, time, zipfile
sys.path.insert(0, "/kit/scripts")
import photo_kit as pk
from PIL import Image, features

WORK, IN, OUT = "/work", "/work/in", "/work/out"

def reset():
    shutil.rmtree(WORK, ignore_errors=True)
    for d in (IN, OUT, WORK + "/brand"):
        os.makedirs(d, exist_ok=True)

def run(argv):
    try:
        pk.main(argv)
        return 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1

def read(path):
    with open(path, "rb") as fh:
        return fh.read()

def preview(img, edge=1000):
    img = img.convert("RGB")
    if max(img.size) > edge:
        s = edge / max(img.size)
        img = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue()

def process(profiles, only):
    argv = ["process", IN, OUT, "--config", WORK + "/config.json", "--overrides", WORK + "/overrides.json",
            "--profile", profiles]
    if only:
        argv += ["--only", only]
    t = time.time()
    code = run(argv)
    seconds = time.time() - t
    report = json.loads(read(OUT + "/report.json")) if os.path.exists(OUT + "/report.json") else {}
    stems = [only] if only else sorted(report)
    files = {}
    for stem in stems:
        if stem not in report:
            continue
        files[stem + "/_before.jpg"] = preview(Image.fromarray(
            (pk.load_rgb(report[stem]["source"], 1000) * 255 + 0.5).astype("uint8"), "RGB"))
        files[stem + "/_after.jpg"] = preview(Image.open(f"{OUT}/{stem}/00_master.png"))
        for root, _, names in os.walk(f"{OUT}/{stem}"):
            for n in names:
                if n.endswith((".jpg", ".webp")) and not n.startswith("card_"):
                    p = os.path.join(root, n)
                    files[os.path.relpath(p, OUT).replace(os.sep, "/")] = read(p)
    sheets = {}
    if os.path.isdir(OUT + "/_review"):
        for n in sorted(os.listdir(OUT + "/_review")):
            sheets[n] = read(f"{OUT}/_review/{n}")
    manifest = read(OUT + "/manifest.csv").decode("utf-8") if os.path.exists(OUT + "/manifest.csv") else ""
    web = json.loads(read(OUT + "/web-manifest.json")) if os.path.exists(OUT + "/web-manifest.json") else {}
    return {"code": code, "seconds": seconds, "report": report, "files": files, "sheets": sheets,
            "manifest": manifest, "web": web}

def cards():
    code = run(["cards", OUT, WORK + "/cards.json", "--config", WORK + "/config.json"])
    files = {}
    for root, _, names in os.walk(OUT):
        for n in names:
            if n.startswith("card_"):
                p = os.path.join(root, n)
                files[os.path.relpath(p, OUT).replace(os.sep, "/")] = read(p)
    return {"code": code, "files": files}

def verify():
    buf = io.StringIO()
    old, sys.stdout = sys.stdout, buf
    try:
        code = run(["verify", OUT, "--json"])
    finally:
        sys.stdout = old
    return {"code": code, "summary": json.loads(buf.getvalue() or "{}")}

def make_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for root, _, names in os.walk(OUT):
            for n in sorted(names):
                p = os.path.join(root, n)
                z.write(p, "photo-kit-out/" + os.path.relpath(p, OUT).replace(os.sep, "/"))
        for n in ("overrides.json", "cards.json", "config.json"):
            if os.path.exists(f"{WORK}/{n}"):
                z.write(f"{WORK}/{n}", "photo-kit-out/" + n)
    return buf.getvalue()

def versions():
    import PIL, numpy, cv2
    return {"photo_kit": pk.__version__, "python": sys.version.split()[0], "pillow": PIL.__version__,
            "numpy": numpy.__version__, "opencv": cv2.__version__, "avif": bool(features.check("avif")),
            "webp": bool(features.check("webp"))}

reset()
`;

let py = null;
let glue = null;

function toJs(proxy) {
  const out = proxy.toJs({ dict_converter: Object.fromEntries, create_pyproxies: false });
  proxy.destroy();
  return out;
}

function bytesMap(obj) {
  // Python bytes arrive as Uint8Array; collect their buffers so they move to the page without a copy
  const transfer = [];
  for (const v of Object.values(obj)) if (v instanceof Uint8Array) transfer.push(v.buffer);
  return transfer;
}

async function init() {
  post({ type: "status", text: "Loading Python (the first visit downloads about 22 MB)" });
  py = await loadPyodide({ indexURL: "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/" });
  py.setStdout({ batched: (line) => post({ type: "log", line }) });
  py.setStderr({ batched: (line) => post({ type: "log", line, error: true }) });
  post({ type: "status", text: "Loading Pillow, numpy and OpenCV" });
  const fonts = Promise.all(NOTO_FILES.map((n) => fetch(NOTO + n).then((r) => r.ok ? r.arrayBuffer() : null)));
  await py.loadPackage(PACKAGES, { messageCallback: () => {} });
  const [script, config] = await Promise.all([
    fetch("photo_kit.py").then((r) => r.text()),
    fetch("config.default.json").then((r) => r.text()),
  ]);
  py.FS.mkdirTree("/usr/share/fonts/truetype/noto");
  (await fonts).forEach((buf, i) => {
    if (buf) py.FS.writeFile("/usr/share/fonts/truetype/noto/" + NOTO_FILES[i], new Uint8Array(buf));
  });
  py.FS.mkdirTree("/kit/scripts");
  py.FS.writeFile("/kit/scripts/photo_kit.py", script);
  py.FS.writeFile("/kit/config.default.json", config);
  await py.runPythonAsync(GLUE);
  glue = py.globals;
  return { versions: toJs(glue.get("versions")()), defaults: JSON.parse(config) };
}

function writeText(path, text) {
  py.FS.writeFile(path, new TextEncoder().encode(text));
}

const handlers = {
  init,
  async addFiles({ files }) {
    if (!heifLoaded && files.some((f) => /\.hei[cf]$/i.test(f.name))) {
      post({ type: "status", text: "Loading the HEIC reader" });
      await py.loadPackage(["pillow-heif"], { messageCallback: () => {} });
      heifLoaded = true;
    }
    for (const f of files) py.FS.writeFile("/work/in/" + f.name, new Uint8Array(f.bytes));
    return { added: files.length };
  },
  removeFile({ name }) {
    try { py.FS.unlink("/work/in/" + name); } catch (e) { /* already gone */ }
    return {};
  },
  reset() {
    glue.get("reset")();
    return {};
  },
  brandFile({ name, bytes }) {
    py.FS.writeFile("/work/brand/" + name, new Uint8Array(bytes));
    return {};
  },
  process({ profiles, only, overrides, config }) {
    writeText("/work/overrides.json", JSON.stringify(overrides, null, 1));
    writeText("/work/config.json", JSON.stringify(config, null, 1));
    return toJs(glue.get("process")(profiles, only || ""));
  },
  cards({ specs, config }) {
    writeText("/work/cards.json", JSON.stringify(specs, null, 1));
    writeText("/work/config.json", JSON.stringify(config, null, 1));
    return toJs(glue.get("cards")());
  },
  verify() {
    return toJs(glue.get("verify")());
  },
  zip() {
    return { zip: toJs(glue.get("make_zip")()) };
  },
};

function post(msg, transfer = []) {
  self.postMessage(msg, transfer);
}

let queue = Promise.resolve();
self.onmessage = (ev) => {
  const { id, cmd, args } = ev.data;
  queue = queue.then(async () => {
    try {
      const result = await handlers[cmd](args || {});
      const transfer = [];
      if (result) for (const key of ["files", "sheets"]) if (result[key]) transfer.push(...bytesMap(result[key]));
      if (result && result.zip) transfer.push(result.zip.buffer);
      post({ id, ok: true, result }, transfer);
    } catch (err) {
      post({ id, ok: false, error: String(err && err.message || err) });
    }
  });
};
