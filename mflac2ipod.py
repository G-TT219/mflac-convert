#!/usr/bin/env python3
"""
mflac2ipod.py — MFLAC (QMCv2) 解密 + 转换工具
将 QQ 音乐 .mflac 加密文件解密为 FLAC，再转换为 M4A(ALAC) 或 MP3。
纯算法实现，无需 QQ 音乐进程。

依赖: ffmpeg/ffprobe (命令行可用), mutagen (pip install mutagen)
用法: python mflac2ipod.py <输入文件或目录> [-o 输出目录] [-f m4a|mp3] [--no-cover]
"""

import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

# ============================================================
#  QMCv2 解密算法 (TEA-CBC + RC4-like)
#  参考: unlock-music 开源项目 (MIT License)
# ============================================================

# TEA 解密密钥 (QQ音乐 QMCv2 静态密钥)
TEA_KEY = bytes([0x33, 0x38, 0x36, 0x5A, 0x4A, 0x59, 0x21, 0x40,
                 0x23, 0x2A, 0x24, 0x25, 0x5E, 0x26, 0x29, 0x28])

FLAC_MAGIC = b'fLaC'
OGG_MAGIC = b'OggS'


def tea_decrypt_block(block: bytes, key: bytes) -> bytes:
    """解密单个 8 字节 TEA 块 (32 轮)"""
    v0, v1 = struct.unpack('>II', block)
    k0, k1, k2, k3 = struct.unpack('>IIII', key)
    delta = 0x9E3779B9
    s = (delta * 32) & 0xFFFFFFFF
    for _ in range(32):
        v1 = (v1 - (((v0 << 4) + k2) ^ (v0 + s) ^ ((v0 >> 5) + k3))) & 0xFFFFFFFF
        v0 = (v0 - (((v1 << 4) + k0) ^ (v1 + s) ^ ((v1 >> 5) + k1))) & 0xFFFFFFFF
        s = (s - delta) & 0xFFFFFFFF
    return struct.pack('>II', v0, v1)


def tea_cbc_decrypt(data: bytes, key: bytes) -> bytes:
    """TEA-CBC 解密 (带 IV 前缀)"""
    if len(data) < 16:
        return b''
    # 第一个 8 字节是加密的 IV
    iv_enc = data[:8]
    iv = tea_decrypt_block(iv_enc, key)
    # 后续数据按 8 字节块 CBC 解密
    out = bytearray()
    prev_cipher = iv_enc
    prev_plain = iv
    pos = 8
    # 跳过 2 字节对齐填充
    if len(data) > 10:
        # 实际数据从 offset 8 开始，但前 2 字节是填充
        pass
    while pos + 8 <= len(data):
        block = data[pos:pos + 8]
        plain = tea_decrypt_block(block, key)
        # CBC: 明文 XOR 前一个密文块
        decrypted = bytes(a ^ b for a, b in zip(plain, prev_cipher))
        out.extend(decrypted)
        prev_cipher = block
        prev_plain = plain
        pos += 8
    # 去掉填充: 第一个块的前 2 字节是随机填充
    if len(out) >= 2:
        out = out[2:]
    return bytes(out)


class QMCRC4:
    """QMCv2 RC4-like 流密码"""

    def __init__(self, key: bytes):
        self.key = key
        self.n = len(key)
        # KSA (与标准 RC4 不同)
        self.S = list(range(256))
        j = 0
        for i in range(256):
            j = (self.S[i] + j + key[i % self.n]) & 0xFF
            self.S[i], self.S[j] = self.S[j], self.S[i]

    def _keystream_byte(self, pos: int) -> int:
        """生成位置 pos 处的密钥流字节"""
        if pos < 0x80:
            # 前 128 字节: 简单 XOR
            return self.S[(self.S[pos & 0xFF] + self.S[(pos * self.S[pos & 0xFF]) & 0xFF]) & 0xFF]
        # 后续字节: 使用位置相关的 KSA 变体
        idx = pos % self.n
        k = self.key[idx]
        si = self.S[(pos + k) & 0xFF]
        sj = self.S[(pos + si) & 0xFF]
        return self.S[(si + sj) & 0xFF]

    def decrypt(self, data: bytes, offset: int = 0) -> bytes:
        """解密数据 (从全局偏移 offset 开始)"""
        out = bytearray(data)
        for i in range(len(out)):
            out[i] ^= self._keystream_byte(offset + i)
        return bytes(out)


def decrypt_ekey(ekey_b64: str) -> bytes:
    """解密 EKey → 得到 RC4 密钥"""
    try:
        ekey_raw = base64.b64decode(ekey_b64)
    except Exception:
        # 尝试 URL-safe base64
        ekey_raw = base64.urlsafe_b64decode(ekey_b64 + '==')
    decrypted = tea_cbc_decrypt(ekey_raw, TEA_KEY)
    # 去掉可能的 null 填充
    decrypted = decrypted.rstrip(b'\x00')
    return decrypted


# ============================================================
#  EKey 提取 (从文件尾部 QTag 或元数据)
# ============================================================

def extract_ekey_from_qtag(data: bytes) -> str | None:
    """从文件尾部 QTag 结构提取 EKey"""
    # 格式: [audio][tag_data][tag_size:4B BE]["QTag":4B]
    if len(data) < 16:
        return None
    # 检查 "QTag" 魔术
    if data[-4:] == b'QTag':
        tag_size = struct.unpack('>I', data[-8:-4])[0]
        if tag_size > 0 and tag_size < len(data) - 8:
            tag_data = data[-(8 + tag_size):-8]
            return _parse_ekey_from_tag(tag_data)
    # 某些版本使用小端
    if data[-4:] == b'QTag':
        tag_size = struct.unpack('<I', data[-8:-4])[0]
        if tag_size > 0 and tag_size < len(data) - 8:
            tag_data = data[-(8 + tag_size):-8]
            return _parse_ekey_from_tag(tag_data)
    return None


def _parse_ekey_from_tag(tag_data: bytes) -> str | None:
    """从 tag 数据中解析 EKey"""
    # 尝试直接 JSON 解析
    text = _try_decode_tag(tag_data)
    if text:
        m = re.search(r'"ekey"\s*:\s*"([^"]+)"', text)
        if m:
            return m.group(1)
    # 尝试正则搜索 base64 模式
    try:
        text_latin = tag_data.decode('latin-1')
        m = re.search(r'ekey["\s:=]+([A-Za-z0-9+/=_-]{20,})', text_latin)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None


def _try_decode_tag(data: bytes) -> str | None:
    """尝试多种方式解码 tag 数据"""
    # 直接 UTF-8
    try:
        text = data.decode('utf-8')
        if 'ekey' in text.lower() or 'EKey' in text:
            return text
    except Exception:
        pass
    # zlib 解压
    try:
        decompressed = zlib.decompress(data)
        text = decompressed.decode('utf-8')
        if 'ekey' in text.lower() or 'EKey' in text:
            return text
    except Exception:
        pass
    # 跳过前几字节后尝试
    for skip in (2, 4, 8):
        try:
            text = data[skip:].decode('utf-8')
            if 'ekey' in text.lower():
                return text
        except Exception:
            pass
    return None


def extract_ekey_from_flac_comment(data: bytes) -> str | None:
    """从 FLAC VORBIS_COMMENT 中提取 EKey (某些版本将 EKey 存在标签里)"""
    # 搜索 base64 编码的 EKey 模式
    # 通常在文件尾部几 KB 内
    tail = data[-8192:] if len(data) > 8192 else data
    try:
        text = tail.decode('latin-1')
        # 查找 EKey 标签
        patterns = [
            r'EKey=([A-Za-z0-9+/=_-]{20,})',
            r'ekey["\s:=]+([A-Za-z0-9+/=_-]{20,})',
        ]
        for pat in patterns:
            m = re.search(pat, text)
            if m:
                return m.group(1)
    except Exception:
        pass
    return None


def find_ekey(data: bytes) -> str | None:
    """综合策略提取 EKey"""
    # 策略 1: QTag 结构
    ekey = extract_ekey_from_qtag(data)
    if ekey:
        return ekey
    # 策略 2: FLAC 注释
    ekey = extract_ekey_from_flac_comment(data)
    if ekey:
        return ekey
    return None


# ============================================================
#  QMCv1 回退 (简单 XOR 掩码)
# ============================================================

def try_qmc_v1_decrypt(data: bytes) -> bytes | None:
    """尝试 QMCv1 掩码检测解密"""
    search_len = min(0x8000, len(data))
    for block_start in range(0, search_len - 128, 128):
        mask = data[block_start:block_start + 128]
        # 用此掩码解密文件头
        test = bytes(data[i] ^ mask[i % 128] for i in range(4))
        if test == FLAC_MAGIC or test == OGG_MAGIC:
            # 找到正确掩码，解密全部数据
            out = bytearray(len(data))
            idx = 0
            mask_idx = 0
            for i in range(len(data)):
                out[i] = data[i] ^ mask[mask_idx]
                idx += 1
                mask_idx += 1
                # 0x8000 边界跳过
                if idx == 0x8000 or (idx > 0x8000 and (idx + 1) % 0x8000 == 0):
                    idx += 1
                    mask_idx += 1
                if mask_idx >= 128:
                    mask_idx -= 128
            return bytes(out)
    return None


# ============================================================
#  主解密流程
# ============================================================

def is_already_decrypted(data: bytes) -> bool:
    """检查数据是否已经是未加密的 FLAC/OGG"""
    return data[:4] == FLAC_MAGIC or data[:4] == OGG_MAGIC


def decrypt_mflac(file_path: str) -> bytes:
    """解密 .mflac 文件，返回解密后的音频数据"""
    with open(file_path, 'rb') as f:
        data = f.read()

    # 已经是明文?
    if is_already_decrypted(data):
        print(f"  [i] 文件未加密，直接处理")
        return data

    # 尝试 QMCv2 (EKey + TEA + RC4)
    ekey_b64 = find_ekey(data)
    if ekey_b64:
        print(f"  [i] 检测到 QMCv2 EKey ({len(ekey_b64)} chars)")
        try:
            rc4_key = decrypt_ekey(ekey_b64)
            if len(rc4_key) > 0:
                print(f"  [i] RC4 密钥长度: {len(rc4_key)} bytes")
                cipher = QMCRC4(rc4_key)
                # 确定音频数据范围 (去掉尾部 tag)
                audio_data = _strip_tail_tag(data)
                decrypted = cipher.decrypt(audio_data)
                if is_already_decrypted(decrypted):
                    print(f"  [OK] QMCv2 解密成功")
                    return decrypted
                # 某些版本前几字节有额外偏移
                for skip in (1, 2, 4, 8, 16, 36, 44):
                    if is_already_decrypted(decrypted[skip:]):
                        print(f"  [OK] QMCv2 解密成功 (跳过 {skip} 字节头)")
                        return decrypted[skip:]
                print(f"  [!] QMCv2 解密结果非 FLAC/OGG 头，尝试其他策略...")
        except Exception as e:
            print(f"  [!] QMCv2 解密异常: {e}")

    # 回退: QMCv1 掩码检测
    print(f"  [i] 尝试 QMCv1 掩码检测...")
    result = try_qmc_v1_decrypt(data)
    if result:
        print(f"  [OK] QMCv1 解密成功")
        return result

    raise RuntimeError(
        f"无法解密 {file_path}\n"
        f"  可能原因: 1) 文件使用 RSA 密钥加密(需更新方案) "
        f"2) 文件已损坏 3) 非标准 QMC 格式"
    )


def _strip_tail_tag(data: bytes) -> bytes:
    """去掉文件尾部的 QTag 结构，返回纯音频数据"""
    if len(data) > 8 and data[-4:] == b'QTag':
        tag_size = struct.unpack('>I', data[-8:-4])[0]
        if 0 < tag_size < len(data) - 8:
            return data[:-(8 + tag_size)]
    return data


# ============================================================
#  音频转换 (ffmpeg)
# ============================================================

def find_ffmpeg() -> str:
    """查找 ffmpeg 可执行文件"""
    # 优先 PATH
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg:
        return ffmpeg
    # 常见 Windows 路径
    candidates = [
        r'.\bin\ffmpeg\ffmpeg.exe',
        r'.\bin\ffmpeg.exe',
        r'C:\ffmpeg\bin\ffmpeg.exe',
        r'D:\ffmpeg-8.1.1-essentials_build\bin\ffmpeg.exe',
    ]
    for c in candidates:
        if os.path.isfile(c):
            return os.path.abspath(c)
    raise FileNotFoundError("找不到 ffmpeg，请确保 ffmpeg 在 PATH 中或放在 ./bin/ffmpeg/ 下")


def find_ffprobe() -> str:
    """查找 ffprobe"""
    ffprobe = shutil.which('ffprobe')
    if ffprobe:
        return ffprobe
    candidates = [
        r'.\bin\ffmpeg\ffprobe.exe',
        r'.\bin\ffprobe.exe',
        r'C:\ffmpeg\bin\ffprobe.exe',
        r'D:\ffmpeg-8.1.1-essentials_build\bin\ffprobe.exe',
    ]
    for c in candidates:
        if os.path.isfile(c):
            return os.path.abspath(c)
    raise FileNotFoundError("找不到 ffprobe")


def convert_audio(input_flac: str, output_file: str, fmt: str, ffmpeg: str) -> bool:
    """将 FLAC 转换为 M4A(ALAC) 或 MP3"""
    if fmt == 'm4a':
        cmd = [
            ffmpeg, '-y', '-i', input_flac,
            '-vn',
            '-c:a', 'alac',
            '-map_metadata', '0',
            '-threads', '4',
            output_file
        ]
    elif fmt == 'mp3':
        cmd = [
            ffmpeg, '-y', '-i', input_flac,
            '-vn',
            '-c:a', 'libmp3lame', '-b:a', '320k',
            '-map_metadata', '0',
            '-threads', '4',
            output_file
        ]
    else:
        raise ValueError(f"不支持的格式: {fmt}")

    result = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode != 0:
        print(f"  [!] ffmpeg 错误: {result.stderr[-500:]}")
        return False
    return True


# ============================================================
#  封面嵌入
# ============================================================

def extract_cover_from_flac(flac_path: str) -> bytes | None:
    """从 FLAC 文件中提取嵌入封面"""
    try:
        from mutagen.flac import FLAC, Picture
        audio = FLAC(flac_path)
        if audio.pictures:
            return audio.pictures[0].data
    except ImportError:
        pass
    except Exception:
        pass
    return None


def embed_cover_m4a(m4a_path: str, cover_data: bytes):
    """将封面嵌入 M4A 文件"""
    try:
        from mutagen.mp4 import MP4, MP4Cover
        audio = MP4(m4a_path)
        if audio.tags is None:
            audio.add_tags()
        # 检测图片格式
        if cover_data[:8] == b'\x89PNG\r\n\x1a\n':
            fmt = MP4Cover.FORMAT_PNG
        else:
            fmt = MP4Cover.FORMAT_JPEG
        audio.tags['covr'] = [MP4Cover(cover_data, imageformat=fmt)]
        audio.save()
    except Exception as e:
        print(f"  [!] 封面嵌入失败: {e}")


def embed_cover_mp3(mp3_path: str, cover_data: bytes):
    """将封面嵌入 MP3 文件 (ID3v2 APIC)"""
    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import APIC, ID3
        audio = MP3(mp3_path)
        if audio.tags is None:
            audio.add_tags()
        mime = 'image/png' if cover_data[:8] == b'\x89PNG\r\n\x1a\n' else 'image/jpeg'
        audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc='Cover', data=cover_data))
        audio.save()
    except Exception as e:
        print(f"  [!] 封面嵌入失败: {e}")


# ============================================================
#  批量处理主流程
# ============================================================

def process_file(mflac_path: str, output_dir: str, fmt: str, ffmpeg: str,
                 embed_cover: bool, temp_dir: str) -> bool:
    """处理单个 .mflac 文件"""
    name = os.path.basename(mflac_path)
    stem = os.path.splitext(name)[0]
    print(f"\n{'='*60}")
    print(f"  处理: {name}")
    print(f"{'='*60}")

    try:
        # 1. 解密
        decrypted = decrypt_mflac(mflac_path)
    except RuntimeError as e:
        print(f"  [FAIL] {e}")
        return False

    # 2. 写入临时 FLAC
    temp_flac = os.path.join(temp_dir, stem + '.flac')
    with open(temp_flac, 'wb') as f:
        f.write(decrypted)

    # 3. 提取封面 (在转换前)
    cover_data = None
    if embed_cover:
        cover_data = extract_cover_from_flac(temp_flac)
        if cover_data:
            print(f"  [i] 已提取嵌入封面 ({len(cover_data)} bytes)")

    # 4. 转换格式
    ext = 'm4a' if fmt == 'm4a' else 'mp3'
    output_path = os.path.join(output_dir, f"{stem}.{ext}")
    print(f"  [i] 转换中: FLAC → {fmt.upper()} ...")
    if not convert_audio(temp_flac, output_path, fmt, ffmpeg):
        return False
    print(f"  [OK] 输出: {output_path}")

    # 5. 嵌入封面
    if embed_cover and cover_data:
        if fmt == 'm4a':
            embed_cover_m4a(output_path, cover_data)
        else:
            embed_cover_mp3(output_path, cover_data)
        print(f"  [OK] 封面已嵌入")

    # 6. 清理临时文件
    try:
        os.remove(temp_flac)
    except Exception:
        pass

    return True


def main():
    parser = argparse.ArgumentParser(
        description='MFLAC (QMCv2) 解密转换工具 — 将 .mflac 转为 M4A(ALAC) 或 MP3',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python mflac2ipod.py song.mflac                    # 单文件 → M4A
  python mflac2ipod.py ./music -f mp3 -o ./output    # 批量 → MP3
  python mflac2ipod.py ./music --no-cover            # 不嵌入封面
        """
    )
    parser.add_argument('input', help='输入的 .mflac 文件或包含 .mflac 的目录')
    parser.add_argument('-o', '--output', default=None, help='输出目录 (默认: 输入同目录下的 converted/)')
    parser.add_argument('-f', '--format', choices=['m4a', 'mp3'], default='m4a',
                        help='输出格式: m4a=ALAC无损 (默认), mp3=320kbps')
    parser.add_argument('--no-cover', action='store_true', help='不嵌入专辑封面')
    parser.add_argument('--keep-flac', action='store_true', help='同时保留解密后的 FLAC 文件')

    args = parser.parse_args()

    # 检查 ffmpeg
    try:
        ffmpeg = find_ffmpeg()
        print(f"[i] ffmpeg: {ffmpeg}")
    except FileNotFoundError as e:
        print(f"[FAIL] {e}")
        sys.exit(1)

    # 检查 mutagen
    if not args.no_cover:
        try:
            import mutagen
        except ImportError:
            print("[!] mutagen 未安装，封面功能不可用。安装: pip install mutagen")
            args.no_cover = True

    # 确定输入文件列表
    input_path = os.path.abspath(args.input)
    if os.path.isfile(input_path):
        files = [input_path]
        default_out = os.path.join(os.path.dirname(input_path), 'converted')
    elif os.path.isdir(input_path):
        files = []
        for root, dirs, fnames in os.walk(input_path):
            for fn in sorted(fnames):
                if fn.lower().endswith('.mflac'):
                    files.append(os.path.join(root, fn))
        default_out = os.path.join(input_path, 'converted')
        if not files:
            print(f"[FAIL] 目录中未找到 .mflac 文件: {input_path}")
            sys.exit(1)
    else:
        print(f"[FAIL] 路径不存在: {input_path}")
        sys.exit(1)

    output_dir = os.path.abspath(args.output) if args.output else default_out
    os.makedirs(output_dir, exist_ok=True)

    # 临时目录
    temp_dir = tempfile.mkdtemp(prefix='mflac_')

    print(f"\n[i] 输入: {len(files)} 个 .mflac 文件")
    print(f"[i] 输出: {output_dir}")
    print(f"[i] 格式: {'M4A (ALAC 无损)' if args.format == 'm4a' else 'MP3 320kbps'}")
    print(f"[i] 封面: {'否' if args.no_cover else '是'}")

    success = 0
    failed = 0
    for f in files:
        ok = process_file(f, output_dir, args.format, ffmpeg,
                          not args.no_cover, temp_dir)
        if ok:
            success += 1
            if args.keep_flac:
                # 重新解密保存 FLAC
                try:
                    decrypted = decrypt_mflac(f)
                    stem = os.path.splitext(os.path.basename(f))[0]
                    flac_out = os.path.join(output_dir, stem + '.flac')
                    with open(flac_out, 'wb') as fout:
                        fout.write(decrypted)
                except Exception:
                    pass
        else:
            failed += 1

    # 清理临时目录
    try:
        shutil.rmtree(temp_dir, ignore_errors=True)
    except Exception:
        pass

    print(f"\n{'='*60}")
    print(f"  完成! 成功: {success}, 失败: {failed}")
    print(f"  输出目录: {output_dir}")
    print(f"{'='*60}")


if __name__ == '__main__':
    main()
