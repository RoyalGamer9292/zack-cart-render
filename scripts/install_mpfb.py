"""Install MPFB 2.0.18 + the MakeHuman system assets pack into this Blender.

Run: blender -b -P scripts/install_mpfb.py [--dl-dir DIR] [--skip-smoke-test]

UNVERIFIED ON A FRESH BLENDER — first Actions run must prove this end to end.
What it does:
  1. Downloads the MPFB 2.0.18 zip from the canonical direct URL
     (files.makehumancommunity.org — verified HTTP 200). The runtime API
     resolution (extensions.blender.org, GitHub releases) is fallback only:
     run #1 proved the extensions API 404s and the GitHub v2.0.18 release
     carries no .zip asset.
  2. Installs it with bpy.ops.extensions.package_install_files, then enables it.
  3. Downloads the MakeHuman system assets pack zip from its canonical
     direct URL, falling back to the asset packs page scrape, and extracts it
     into MPFB's user data dir, mirroring how "Load pack from zip file" lays
     the files out (<config>/extensions/.user/user_default/mpfb/data/...).
  4. Smoke test (unless --skip-smoke-test): deserialize ONE human with the
     exact asset set build.py uses (male_casualsuit03 / shoes06 / short02) and
     confirm the body object exists. Exits non-zero with a clear message on
     any failure — the workflow must fail loudly here, not at frame 1.
Zips are cached in --dl-dir (default /tmp/mpfb-dl); re-runs skip downloads.
"""
import bpy
import json
import os
import re
import shutil
import sys
import urllib.request
import zipfile

MPFB_VERSION = "2.0.18"
# Canonical direct downloads (verified HTTP 200 on 11 Dec 2026: plugin 45 MB,
# pack 281 MB). Run #1 proved the APIs are broken: extensions.blender.org
# returns 404 for the MPFB endpoint, and the GitHub v2.0.18 release carries
# no .zip asset — so direct-first, APIs only as fallback.
MPFB_DIRECT_URL = "https://files.makehumancommunity.org/plugins/mpfb2-latest.zip"
PACK_DIRECT_URL = ("https://files.makehumancommunity.org/asset_packs/"
                   "makehuman_system_assets/makehuman_system_assets_cc0.zip")
PACK_PAGE = ("https://static.makehumancommunity.org/assets/assetpacks/"
             "makehuman_system_assets.html")
# one asset build.py needs — if this file exists after the pack install, the
# pack landed in the right place
PROBE_ASSET = os.path.join("data", "clothes", "male_casualsuit03",
                           "male_casualsuit03.mhclo")


def log(msg):
    print("[INSTALL_MPFB] " + msg, flush=True)


def http_get(url, dest=None):
    req = urllib.request.Request(url, headers={"User-Agent": "cart-project/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    if dest:
        with open(dest, "wb") as f:
            f.write(data)
        return dest
    return data


def _url_ok(url):
    """HEAD check: is this direct download reachable right now?"""
    try:
        req = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": "cart-project/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception:
        return False


def find_zip_url(obj, want):
    """Recursively search a JSON structure for a .zip URL containing `want`."""
    if isinstance(obj, dict):
        for v in obj.values():
            r = find_zip_url(v, want)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_zip_url(v, want)
            if r:
                return r
    elif isinstance(obj, str) and obj.endswith(".zip") and want in obj.lower():
        return obj
    return None


def resolve_mpfb_url():
    if _url_ok(MPFB_DIRECT_URL):
        log("MPFB zip direct: " + MPFB_DIRECT_URL)
        return MPFB_DIRECT_URL
    log("direct MPFB URL unreachable, falling back to APIs")
    try:
        data = json.loads(http_get("https://extensions.blender.org/api/v1/extensions/mpfb/"))
        url = find_zip_url(data, "mpfb")
        if url:
            log("MPFB zip from extensions.blender.org: " + url)
            return url
    except Exception as e:  # noqa: BLE001
        log("extensions API failed (%s), trying GitHub" % e)
    data = json.loads(http_get(
        "https://api.github.com/repos/makehumancommunity/mpfb2/releases/tags/v2.0.18"))
    for a in data.get("assets", []):
        if a["name"].endswith(".zip"):
            log("MPFB zip from GitHub release: " + a["browser_download_url"])
            return a["browser_download_url"]
    raise RuntimeError("could not resolve MPFB zip URL from either API")


def resolve_pack_url():
    if _url_ok(PACK_DIRECT_URL):
        log("system pack zip direct: " + PACK_DIRECT_URL)
        return PACK_DIRECT_URL
    log("direct pack URL unreachable, falling back to pack page scrape")
    html = http_get(PACK_PAGE).decode("utf-8", "replace")
    hrefs = re.findall(r'href=["\']([^"\']+\.zip[^"\']*)["\']', html, re.I)
    for h in hrefs:
        if "system" in h.lower():
            url = h if h.startswith("http") else "https://static.makehumancommunity.org" + h
            log("system pack zip from asset packs page: " + url)
            return url
    if hrefs:
        url = hrefs[0]
        url = url if url.startswith("http") else "https://static.makehumancommunity.org" + url
        log("WARNING: no 'system' zip on pack page, using first zip: " + url)
        return url
    raise RuntimeError("no .zip link found on the system assets pack page")


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    dl_dir = "/tmp/mpfb-dl"
    skip_smoke = False
    i = 0
    while i < len(argv):
        if argv[i] == "--dl-dir" and i + 1 < len(argv):
            dl_dir = argv[i + 1]
            i += 2
        elif argv[i] == "--skip-smoke-test":
            skip_smoke = True
            i += 1
        else:
            i += 1
    os.makedirs(dl_dir, exist_ok=True)

    mpfb_zip = os.path.join(dl_dir, "mpfb-%s.zip" % MPFB_VERSION)
    if not (os.path.exists(mpfb_zip) and os.path.getsize(mpfb_zip) > 10_000_000):
        http_get(resolve_mpfb_url(), mpfb_zip)
    log("MPFB zip: %s (%.1f MB)" % (mpfb_zip, os.path.getsize(mpfb_zip) / 1e6))

    bpy.ops.extensions.package_install_files(filepath=mpfb_zip, repo="user_default")
    import addon_utils
    addon_utils.enable("bl_ext.user_default.mpfb", default_set=True)
    # NOTE: plain `import mpfb` does NOT work in a fresh background Blender
    # even after enable (ModuleNotFoundError) — the extension is only
    # importable via its bl_ext path in this process (proven 11 Dec 2026).
    import bl_ext.user_default.mpfb as mpfb  # noqa: F401
    log("MPFB %s installed + enabled" % MPFB_VERSION)

    # user data dir: <config>/extensions/.user/user_default/mpfb
    ext_file = mpfb.__file__
    cfg = ext_file
    while os.path.basename(cfg) not in ("extensions", ""):
        cfg = os.path.dirname(cfg)
    user_dir = os.path.join(cfg, ".user", "user_default", "mpfb")
    os.makedirs(user_dir, exist_ok=True)
    log("MPFB user data dir: " + user_dir)

    pack_zip = os.path.join(dl_dir, "makehuman_system_assets.zip")
    if not (os.path.exists(pack_zip) and os.path.getsize(pack_zip) > 1_000_000):
        http_get(resolve_pack_url(), pack_zip)
    log("system pack zip: %s (%.1f MB)" % (pack_zip, os.path.getsize(pack_zip) / 1e6))
    with zipfile.ZipFile(pack_zip) as z:
        names = z.namelist()
        has_data_prefix = any(n.startswith("data/") for n in names)
        for n in names:
            if n.endswith("/"):
                continue
            target = os.path.join(user_dir, n) if has_data_prefix else \
                os.path.join(user_dir, "data", n)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(n) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    log("system pack extracted (data/ prefix in zip: %s)" % has_data_prefix)
    if not os.path.exists(os.path.join(user_dir, PROBE_ASSET)):
        raise RuntimeError("probe asset missing after pack install: " + PROBE_ASSET)
    log("probe asset present: " + PROBE_ASSET)

    if not skip_smoke:
        from bl_ext.user_default.mpfb.services.humanservice import HumanService
        info = HumanService._create_default_human_info_dict()
        info["gender"] = "male"
        info["hair"] = "short02/short02.mhclo"
        info["clothes"] = ["male_casualsuit03/male_casualsuit03.mhclo",
                           "shoes06/shoes06.mhclo"]
        info["skin_mhmat"] = "middleage_asian_male/middleage_asian_male.mhmat"
        info["skin_material_type"] = "ENHANCED_SSS"
        st = HumanService.get_default_deserialization_settings()
        body = HumanService.deserialize_from_dict(info, st)
        if body is None or body.name not in bpy.data.objects:
            raise RuntimeError("MPFB smoke test: deserialize returned no body")
        log("MPFB_SMOKE_OK body=%s objects=%d" % (body.name, len(bpy.data.objects)))
        bpy.data.objects.remove(body, do_unlink=True)
    log("INSTALL_MPFB_DONE")


main()
