#!/usr/bin/env python3
"""CRX3 csomag és Chromium update.xml + policy generálása offline (openssl segítségével)."""
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import zipfile


def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_bytes(field_num, data):
    return _varint((field_num << 3) | 2) + _varint(len(data)) + data


def _zip_dir(src_dir):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(src_dir):
            for fn in sorted(files):
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, src_dir).replace("\\", "/")
                zf.write(full, rel)
    return buf.getvalue()


def _ensure_key(key_path):
    if os.path.isfile(key_path):
        os.chmod(key_path, 0o600)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(key_path)), exist_ok=True)
        pem = subprocess.run(  # noqa: S603  # fix openssl genrsa parancslista
            ["openssl", "genrsa", "2048"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).stdout
        tmp = f"{key_path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, key_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    pub_der = subprocess.check_output(  # noqa: S603  # fix openssl rsa parancslista
        ["openssl", "rsa", "-in", key_path, "-pubout", "-outform", "DER"],
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    return pub_der


def _ext_id_from_pub(pub_der):
    digest = hashlib.sha256(pub_der).digest()[:16]
    ext_id = "".join(chr(ord("a") + (b >> 4)) + chr(ord("a") + (b & 0x0F)) for b in digest)
    return digest, ext_id


def build_crx3(src_dir, out_dir, codebase_url):
    os.makedirs(out_dir, exist_ok=True)
    key_path = os.path.join(out_dir, "yt-ext.pem")
    crx_path = os.path.join(out_dir, "yt-ext.crx")
    xml_path = os.path.join(out_dir, "update.xml")

    with open(os.path.join(src_dir, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)
    version = manifest.get("version", "1.0.0")

    pub_der = _ensure_key(key_path)
    crx_id, ext_id = _ext_id_from_pub(pub_der)
    zip_bytes = _zip_dir(src_dir)

    signed_header_data = _pb_bytes(1, crx_id)
    to_sign = (
        b"CRX3 SignedData\x00"
        + struct.pack("<I", len(signed_header_data))
        + signed_header_data
        + zip_bytes
    )
    sig = subprocess.run(  # noqa: S603  # fix openssl dgst parancslista
        ["openssl", "dgst", "-sha256", "-sign", key_path],
        input=to_sign, capture_output=True, check=True, timeout=30,
    ).stdout

    proof = _pb_bytes(1, pub_der) + _pb_bytes(2, sig)
    header = _pb_bytes(2, proof) + _pb_bytes(10000, signed_header_data)
    crx_bytes = b"Cr24" + struct.pack("<II", 3, len(header)) + header + zip_bytes

    with open(crx_path + ".tmp", "wb") as f:
        f.write(crx_bytes)
    os.chmod(crx_path + ".tmp", 0o644)
    os.replace(crx_path + ".tmp", crx_path)

    xml_txt = (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        "<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
        f"  <app appid='{ext_id}'>\n"
        f"    <updatecheck codebase='{codebase_url}' version='{version}' />\n"
        "  </app>\n"
        "</gupdate>\n"
    )
    with open(xml_path + ".tmp", "w", encoding="utf-8") as f:
        f.write(xml_txt)
    os.chmod(xml_path + ".tmp", 0o644)
    os.replace(xml_path + ".tmp", xml_path)
    return ext_id


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Használat: pack-crx.py <src_yt_ext_dir> <out_dir> [policy_json]", file=sys.stderr)
        sys.exit(64)
    src_d, out_d = sys.argv[1], sys.argv[2]
    eid = build_crx3(src_d, out_d, f"file://{out_d.rstrip('/')}/yt-ext.crx")
    if len(sys.argv) >= 4:
        pol_path = sys.argv[3]
        os.makedirs(os.path.dirname(pol_path), exist_ok=True)
        pol = {
            "ExtensionInstallForcelist": [f"{eid};file://{out_d.rstrip('/')}/update.xml"],
            "ExtensionInstallSources": [f"file://{out_d.rstrip('/')}/*"],
            "RestoreOnStartup": 5,
        }
        with open(pol_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(pol, f, indent=2)
            f.write("\n")
        os.chmod(pol_path + ".tmp", 0o644)
        os.replace(pol_path + ".tmp", pol_path)
    print(eid)
