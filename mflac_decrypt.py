#!/usr/bin/env python3
"""
mflac_decrypt.py — 通过 Frida 调用 QQ 音乐内置解密接口解密 .mflac 文件
需要: QQ 音乐正在运行, frida (pip install frida), ffmpeg
"""
import frida
import os
import sys
import subprocess
import shutil
import argparse
import tempfile

HOOK_JS = r"""
const TARGET_DLL = "QQMusicCommon.dll";

var ctorAddr = Module.findExportByName(TARGET_DLL, "??0EncAndDesMediaFile@@QAE@XZ");
var dtorAddr = Module.findExportByName(TARGET_DLL, "??1EncAndDesMediaFile@@QAE@XZ");
var openAddr = Module.findExportByName(TARGET_DLL, "?Open@EncAndDesMediaFile@@QAE_NPB_W_N1@Z");
var getSizeAddr = Module.findExportByName(TARGET_DLL, "?GetSize@EncAndDesMediaFile@@QAEKXZ");
var readAddr = Module.findExportByName(TARGET_DLL, "?Read@EncAndDesMediaFile@@QAEKPAEK_J@Z");

if (!ctorAddr || !dtorAddr || !openAddr || !getSizeAddr || !readAddr) {
    send({type: "error", msg: "Cannot find EncAndDesMediaFile exports in " + TARGET_DLL});
} else {
    var Ctor = new NativeFunction(ctorAddr, "pointer", ["pointer"], "thiscall");
    var Dtor = new NativeFunction(dtorAddr, "void", ["pointer"], "thiscall");
    var Open = new NativeFunction(openAddr, "bool", ["pointer", "pointer", "bool", "bool"], "thiscall");
    var GetSize = new NativeFunction(getSizeAddr, "uint32", ["pointer"], "thiscall");
    var Read = new NativeFunction(readAddr, "uint", ["pointer", "pointer", "uint32", "uint64"], "thiscall");

    rpc.exports = {
        decrypt: function (srcPath, dstPath) {
            var obj = Memory.alloc(0x40);
            Ctor(obj);

            var srcUtf16 = Memory.allocUtf16String(srcPath);
            var ok = Open(obj, srcUtf16, 1, 0);
            if (!ok) {
                Dtor(obj);
                return {success: false, error: "Open failed"};
            }

            var size = GetSize(obj);
            if (size === 0) {
                Dtor(obj);
                return {success: false, error: "GetSize returned 0"};
            }

            var buf = Memory.alloc(size);
            var bytesRead = Read(obj, buf, size, 0);
            Dtor(obj);

            if (bytesRead === 0) {
                return {success: false, error: "Read returned 0 bytes"};
            }

            var data = buf.readByteArray(bytesRead);
            var f = new File(dstPath, "wb");
            f.write(data);
            f.close();

            return {success: true, size: bytesRead};
        }
    };
    send({type: "ready"});
}
"""


def find_ffmpeg():
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg:
        return ffmpeg
    candidates = [
        r'D:\ffmpeg-8.1.1-essentials_build\bin\ffmpeg.exe',
        r'C:\ffmpeg\bin\ffmpeg.exe',
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def decrypt_file(session, script, src_path, dst_path):
    """调用 Frida RPC 解密单个文件"""
    result = script.exports_sync.decrypt(src_path, dst_path)
    return result


def convert_to_m4a(ffmpeg, flac_path, m4a_path):
    """FLAC -> M4A (ALAC)"""
    cmd = [ffmpeg, '-y', '-i', flac_path, '-vn', '-c:a', 'alac',
           '-map_metadata', '0', '-threads', '4', m4a_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0


def convert_to_mp3(ffmpeg, flac_path, mp3_path):
    """FLAC -> MP3 320k"""
    cmd = [ffmpeg, '-y', '-i', flac_path, '-vn', '-c:a', 'libmp3lame',
           '-b:a', '320k', '-map_metadata', '0', '-threads', '4', mp3_path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0


def embed_cover_m4a(m4a_path, flac_path):
    """从 FLAC 提取封面嵌入 M4A"""
    try:
        from mutagen.flac import FLAC
        from mutagen.mp4 import MP4, MP4Cover
        flac = FLAC(flac_path)
        if not flac.pictures:
            return False
        pic_data = flac.pictures[0].data
        audio = MP4(m4a_path)
        if audio.tags is None:
            audio.add_tags()
        fmt = MP4Cover.FORMAT_PNG if pic_data[:4] == b'\x89PNG' else MP4Cover.FORMAT_JPEG
        audio.tags['covr'] = [MP4Cover(pic_data, imageformat=fmt)]
        audio.save()
        return True
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description='MFLAC decrypt via QQ Music + Frida')
    parser.add_argument('input', help='.mflac file or directory')
    parser.add_argument('-o', '--output', default=None, help='Output directory')
    parser.add_argument('-f', '--format', choices=['m4a', 'mp3', 'flac'], default='m4a')
    parser.add_argument('--no-cover', action='store_true')
    args = parser.parse_args()

    # Collect input files
    input_path = os.path.abspath(args.input)
    if os.path.isfile(input_path):
        files = [input_path]
        out_dir = args.output or os.path.dirname(input_path)
    elif os.path.isdir(input_path):
        files = []
        for root, _, fnames in os.walk(input_path):
            for fn in sorted(fnames):
                if fn.lower().endswith('.mflac'):
                    files.append(os.path.join(root, fn))
        out_dir = args.output or os.path.join(input_path, 'converted')
    else:
        print(f"[FAIL] Path not found: {input_path}")
        sys.exit(1)

    if not files:
        print("[FAIL] No .mflac files found")
        sys.exit(1)

    os.makedirs(out_dir, exist_ok=True)
    ffmpeg = find_ffmpeg()

    print(f"[i] Files: {len(files)}")
    print(f"[i] Output: {out_dir}")
    print(f"[i] Format: {args.format}")
    print(f"[i] Attaching to QQMusic.exe ...")

    # Attach Frida
    try:
        session = frida.attach("QQMusic.exe")
    except Exception as e:
        print(f"[FAIL] Cannot attach to QQMusic.exe: {e}")
        print("       Make sure QQ Music is running.")
        sys.exit(1)

    script = session.create_script(HOOK_JS)
    error_msg = [None]

    def on_message(message, data):
        if message['type'] == 'send':
            payload = message['payload']
            if isinstance(payload, dict) and payload.get('type') == 'error':
                error_msg[0] = payload['msg']

    script.on('message', on_message)
    script.load()

    if error_msg[0]:
        print(f"[FAIL] {error_msg[0]}")
        session.detach()
        sys.exit(1)

    print("[i] Hook loaded, decrypting...\n")

    temp_dir = tempfile.mkdtemp(prefix='mflac_dec_')
    success = 0
    failed = 0

    for i, fpath in enumerate(files, 1):
        fname = os.path.basename(fpath)
        stem = os.path.splitext(fname)[0]
        print(f"[{i}/{len(files)}] {fname}")

        # Decrypt to temp FLAC
        temp_flac = os.path.join(temp_dir, stem + '.flac')
        try:
            result = decrypt_file(session, script, fpath, temp_flac)
        except Exception as e:
            print(f"  [FAIL] Decrypt error: {e}")
            failed += 1
            continue

        if not result or not result.get('success'):
            err = result.get('error', 'unknown') if result else 'null result'
            print(f"  [FAIL] {err}")
            failed += 1
            continue

        dec_size = result.get('size', 0)
        print(f"  [OK] Decrypted: {dec_size} bytes")

        # Verify it's actually FLAC/OGG
        with open(temp_flac, 'rb') as f:
            magic = f.read(4)
        if magic == b'fLaC':
            print(f"  [i] Format: FLAC")
        elif magic == b'OggS':
            print(f"  [i] Format: OGG")
            # Rename to .ogg for ffmpeg
            temp_ogg = temp_flac.replace('.flac', '.ogg')
            os.rename(temp_flac, temp_ogg)
            temp_flac = temp_ogg
        else:
            print(f"  [!] Warning: unknown header {magic.hex()}, trying anyway...")

        # Output
        if args.format == 'flac':
            out_path = os.path.join(out_dir, stem + '.flac')
            shutil.copy2(temp_flac, out_path)
            print(f"  [OK] Saved: {out_path}")
            success += 1
        elif args.format == 'm4a':
            out_path = os.path.join(out_dir, stem + '.m4a')
            if ffmpeg and convert_to_m4a(ffmpeg, temp_flac, out_path):
                if not args.no_cover:
                    if embed_cover_m4a(out_path, temp_flac):
                        print(f"  [i] Cover embedded")
                print(f"  [OK] Output: {out_path}")
                success += 1
            else:
                print(f"  [FAIL] Conversion failed")
                failed += 1
        elif args.format == 'mp3':
            out_path = os.path.join(out_dir, stem + '.mp3')
            if ffmpeg and convert_to_mp3(ffmpeg, temp_flac, out_path):
                print(f"  [OK] Output: {out_path}")
                success += 1
            else:
                print(f"  [FAIL] Conversion failed")
                failed += 1

        # Cleanup temp
        try:
            os.remove(temp_flac)
        except Exception:
            pass

    # Cleanup
    session.detach()
    try:
        shutil.rmtree(temp_dir, ignore_errors=True)
    except Exception:
        pass

    print(f"\n{'='*50}")
    print(f"  Done! Success: {success}, Failed: {failed}")
    print(f"  Output: {out_dir}")
    print(f"{'='*50}")


if __name__ == '__main__':
    main()
