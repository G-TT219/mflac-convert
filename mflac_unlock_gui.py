#!/usr/bin/env python3
"""
MFLAC Unlock v2 — 现代 GUI 版 MFLAC 解密转换工具
需要: QQ 音乐正在运行, frida (pip install frida), ffmpeg, mutagen (pip install mutagen)
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk
from pathlib import Path

# ─── 高 DPI 支持 ───
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# ─── 颜色主题 ───
C = {
    'bg':       '#13141f',
    'surface':  '#1c1d2e',
    'card':     '#222338',
    'card_h':   '#282a44',
    'border':   '#33355a',
    'accent':   '#6c63ff',
    'accent_h': '#8b83ff',
    'accent_d': '#4a42cc',
    'green':    '#4ecdc4',
    'green_d':  '#2ea89f',
    'red':      '#ff6b6b',
    'orange':   '#ffa94d',
    'text':     '#eaeaf4',
    'text2':    '#a0a0c0',
    'text3':    '#6a6a90',
}

FFMPEG = shutil.which('ffmpeg') or r'D:\ffmpeg-8.1.1-essentials_build\bin\ffmpeg.exe'

HOOK_JS = r"""
var mod = Process.getModuleByName('QQMusicCommon.dll');
var Ctor = new NativeFunction(mod.getExportByName('??0EncAndDesMediaFile@@QAE@XZ'), 'pointer', ['pointer'], 'thiscall');
var Dtor = new NativeFunction(mod.getExportByName('??1EncAndDesMediaFile@@QAE@XZ'), 'void', ['pointer'], 'thiscall');
var Open = new NativeFunction(mod.getExportByName('?Open@EncAndDesMediaFile@@QAE_NPB_W_N1@Z'), 'bool', ['pointer', 'pointer', 'bool', 'bool'], 'thiscall');
var GetSize = new NativeFunction(mod.getExportByName('?GetSize@EncAndDesMediaFile@@QAEKXZ'), 'uint32', ['pointer'], 'thiscall');
var Read = new NativeFunction(mod.getExportByName('?Read@EncAndDesMediaFile@@QAEKPAEK_J@Z'), 'uint', ['pointer', 'pointer', 'uint32', 'uint64'], 'thiscall');
rpc.exports = {
    decrypt: function(srcBytes, dstDir) {
        var obj = Memory.alloc(0x28);
        Ctor(obj);
        var srcBuf = Memory.alloc(srcBytes.length);
        srcBuf.writeByteArray(srcBytes);
        var ok = Open(obj, srcBuf, 1, 0);
        if (!ok) { Dtor(obj); return {ok:false, err:'Open failed'}; }
        var sz = GetSize(obj);
        if (sz === 0) { Dtor(obj); return {ok:false, err:'Size=0'}; }
        var buf = Memory.alloc(sz);
        var n = Read(obj, buf, sz, 0);
        Dtor(obj);
        var dst = dstDir + '\\dec_out.bin';
        var f = new File(dst, 'wb'); f.write(buf.readByteArray(n)); f.close();
        return {ok:true, size:n};
    }
};
"""


class RoundedButton(tk.Button):
    """现代风格按钮控件"""
    def __init__(self, parent, text, command, bg=C['accent'], fg='white',
                 font=('Segoe UI', 10, 'bold'), width=120, height=36, radius=8, **kw):
        self._normal_bg = bg
        self._disabled_bg = C['text3']
        super().__init__(parent, text=text, command=command, font=font,
                         bg=bg, fg=fg, activebackground=C['accent_h'],
                         activeforeground=fg, relief='flat', bd=0,
                         cursor='hand2', highlightthickness=0,
                         padx=16, pady=10, **kw)
        self._cmd = command

    def set_disabled(self, disabled, text=None):
        if text:
            self.configure(text=text)
        if disabled:
            self.configure(state='disabled', bg=self._disabled_bg,
                           disabledforeground='#ccc')
        else:
            self.configure(state='normal', bg=self._normal_bg)

    def set_text(self, text):
        self.configure(text=text)

    def set_bg(self, bg):
        self._normal_bg = bg
        self.configure(bg=bg)


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("MFLAC Unlock")
        self.root.geometry("720x680")
        self.root.configure(bg=C['bg'])
        self.root.resizable(False, False)
        # 窗口居中
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - 720) // 2
        y = (self.root.winfo_screenheight() - 680) // 2
        self.root.geometry(f"+{x}+{y}")

        self.files = []
        self.out_dir = tk.StringVar()
        self.fmt = tk.StringVar(value='m4a')
        self.cover_var = tk.BooleanVar(value=True)
        self.running = False
        self.session = None
        self.script = None
        self._start_time = 0

        self._build_ui()

    # ─── UI 构建 ───
    def _build_ui(self):
        r = self.root
        pad = {'padx': 24}

        # ── 标题区 ──
        title_frame = tk.Frame(r, bg=C['bg'])
        title_frame.pack(fill='x', **pad, pady=(22, 0))

        tk.Label(title_frame, text="MFLAC Unlock", font=('Segoe UI', 24, 'bold'),
                 bg=C['bg'], fg=C['text']).pack(side='left')

        # QQ Music 状态指示
        self.status_dot = tk.Label(title_frame, text="\u25cf", font=('Segoe UI', 10),
                                   bg=C['bg'], fg=C['text3'])
        self.status_dot.pack(side='right', padx=(0, 4))
        self.status_label = tk.Label(title_frame, text="Checking...",
                                     font=('Segoe UI', 9), bg=C['bg'], fg=C['text3'])
        self.status_label.pack(side='right')

        tk.Label(r, text="QQ Music .mflac \u2192 M4A / MP3 / FLAC  \u00b7  Batch Decrypt & Convert",
                 font=('Segoe UI', 10), bg=C['bg'], fg=C['text3']).pack(anchor='w', **pad, pady=(2, 18))

        # ── 文件选择卡片 ──
        card1 = tk.Frame(r, bg=C['card'], highlightbackground=C['border'],
                         highlightthickness=1)
        card1.pack(fill='x', **pad, pady=(0, 12))

        header1 = tk.Frame(card1, bg=C['card'])
        header1.pack(fill='x', padx=14, pady=(12, 6))
        tk.Label(header1, text="INPUT", font=('Segoe UI', 9, 'bold'),
                 bg=C['card'], fg=C['accent']).pack(side='left')
        self.file_count_badge = tk.Label(header1, text="", font=('Segoe UI', 9),
                                         bg=C['card'], fg=C['text3'])
        self.file_count_badge.pack(side='right')

        file_row = tk.Frame(card1, bg=C['card'])
        file_row.pack(fill='x', padx=14, pady=(0, 12))

        self.file_label = tk.Label(file_row, text="  \u62d6\u62fd\u6587\u4ef6\u5230\u6b64\u5904\uff0c\u6216\u70b9\u51fb\u9009\u62e9\u6587\u4ef6/\u6587\u4ef6\u5939",
                                   font=('Segoe UI', 10), bg=C['surface'], fg=C['text3'],
                                   anchor='w', padx=12, pady=10, relief='flat',
                                   highlightbackground=C['border'], highlightthickness=1)
        self.file_label.pack(side='left', fill='x', expand=True)
        self.file_label.bind('<Button-1>', lambda e: self._browse_input())
        # hover effect
        self.file_label.bind('<Enter>', lambda e: self.file_label.configure(bg=C['card_h']))
        self.file_label.bind('<Leave>', lambda e: self.file_label.configure(bg=C['surface']))

        btn_frame = tk.Frame(file_row, bg=C['card'])
        btn_frame.pack(side='right', padx=(10, 0))
        self._small_btn(btn_frame, "\u6587\u4ef6", self._browse_input)
        self._small_btn(btn_frame, "\u6587\u4ef6\u5939", self._browse_folder)

        # ── 输出 + 格式卡片 ──
        card2 = tk.Frame(r, bg=C['card'], highlightbackground=C['border'],
                         highlightthickness=1)
        card2.pack(fill='x', **pad, pady=(0, 12))

        row_out = tk.Frame(card2, bg=C['card'])
        row_out.pack(fill='x', padx=14, pady=(12, 8))
        tk.Label(row_out, text="\u8f93\u51fa\u76ee\u5f55", font=('Segoe UI', 9, 'bold'),
                 bg=C['card'], fg=C['accent'], width=8, anchor='w').pack(side='left')
        out_entry = tk.Entry(row_out, textvariable=self.out_dir, font=('Segoe UI', 10),
                             bg=C['surface'], fg=C['text'], insertbackground=C['text'],
                             relief='flat', bd=0, highlightbackground=C['border'],
                             highlightthickness=1)
        out_entry.pack(side='left', fill='x', expand=True, ipady=7, padx=(4, 8))
        self._small_btn(row_out, "...", self._browse_output, width=4)

        row_fmt = tk.Frame(card2, bg=C['card'])
        row_fmt.pack(fill='x', padx=14, pady=(0, 12))
        tk.Label(row_fmt, text="\u8f93\u51fa\u683c\u5f0f", font=('Segoe UI', 9, 'bold'),
                 bg=C['card'], fg=C['accent'], width=8, anchor='w').pack(side='left')

        for val, label in [('m4a', 'M4A (ALAC)'), ('mp3', 'MP3 320k'), ('flac', 'FLAC')]:
            rb = tk.Radiobutton(row_fmt, text=label, variable=self.fmt, value=val,
                                font=('Segoe UI', 10), bg=C['card'], fg=C['text'],
                                selectcolor=C['surface'], activebackground=C['card'],
                                activeforeground=C['accent'], relief='flat',
                                indicatoron=True)
            rb.pack(side='left', padx=(4, 18))

        cb = tk.Checkbutton(row_fmt, text="\u5d4c\u5165\u5c01\u9762", variable=self.cover_var,
                            font=('Segoe UI', 10), bg=C['card'], fg=C['text2'],
                            selectcolor=C['surface'], activebackground=C['card'],
                            relief='flat')
        cb.pack(side='right')

        # ── 开始按钮 ──
        btn_row = tk.Frame(r, bg=C['bg'])
        btn_row.pack(fill='x', **pad, pady=(4, 12))
        self.start_btn = RoundedButton(btn_row, "\u5f00\u59cb\u8f6c\u6362", self._start,
                                       font=('Segoe UI', 13, 'bold'))
        self.start_btn.pack(fill='x', ipady=8)

        # ── 进度区 ──
        prog_frame = tk.Frame(r, bg=C['bg'])
        prog_frame.pack(fill='x', **pad, pady=(0, 4))

        self.progress = ttk.Progressbar(prog_frame, length=672, mode='determinate')
        self.progress.pack(side='left', fill='x', expand=True)
        self._style_progress()

        self.prog_label = tk.Label(prog_frame, text="", font=('Segoe UI', 9),
                                   bg=C['bg'], fg=C['text2'], width=14, anchor='e')
        self.prog_label.pack(side='right', padx=(8, 0))

        # ── 日志区域 ──
        log_outer = tk.Frame(r, bg=C['surface'], highlightbackground=C['border'],
                             highlightthickness=1)
        log_outer.pack(fill='both', expand=True, **pad, pady=(8, 12))

        # 日志标题栏
        log_header = tk.Frame(log_outer, bg=C['surface'])
        log_header.pack(fill='x', padx=2, pady=(6, 0))
        tk.Label(log_header, text="LOG", font=('Segoe UI', 8, 'bold'),
                 bg=C['surface'], fg=C['text3']).pack(side='left', padx=8)
        clear_btn = tk.Label(log_header, text="\u6e05\u7a7a", font=('Segoe UI', 8),
                             bg=C['surface'], fg=C['text3'], cursor='hand2')
        clear_btn.pack(side='right', padx=8)
        clear_btn.bind('<Button-1>', lambda e: self._clear_log())

        self.log = tk.Text(log_outer, font=('Cascadia Code', 9), bg=C['surface'],
                           fg=C['text2'], insertbackground=C['text'], relief='flat',
                           bd=0, padx=12, pady=6, state='disabled', height=9,
                           wrap='word')
        self.log.pack(fill='both', expand=True, padx=2, pady=(2, 6))
        self.log.tag_configure('ok', foreground=C['green'])
        self.log.tag_configure('err', foreground=C['red'])
        self.log.tag_configure('info', foreground=C['text3'])
        self.log.tag_configure('warn', foreground=C['orange'])
        self.log.tag_configure('title', foreground=C['text'], font=('Cascadia Code', 9, 'bold'))

        # ── 底部状态栏 ──
        self.footer = tk.Label(r, text="MFLAC Unlock v2  \u00b7  Powered by Frida + ffmpeg",
                               font=('Segoe UI', 8), bg=C['bg'], fg=C['text3'])
        self.footer.pack(pady=(0, 8))

        # Drag & drop (Windows)
        try:
            from tkinterdnd2 import DND_FILES
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind('<<Drop>>', self._on_drop)
        except ImportError:
            pass

        # 检测 QQ Music 状态
        self._check_qqmusic()

    def _small_btn(self, parent, text, cmd, width=7):
        b = tk.Button(parent, text=text, font=('Segoe UI', 9), bg=C['surface'],
                      fg=C['text'], activebackground=C['border'], activeforeground=C['text'],
                      relief='flat', bd=0, cursor='hand2', command=cmd, width=width, pady=5,
                      highlightbackground=C['border'], highlightthickness=1)
        b.pack(side='left', padx=(6, 0))
        return b

    def _style_progress(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('Custom.Horizontal.TProgressbar',
                        troughcolor=C['surface'], background=C['accent'],
                        thickness=8, borderwidth=0)
        self.progress.configure(style='Custom.Horizontal.TProgressbar')

    def _check_qqmusic(self):
        """检测 QQ Music 是否运行"""
        def _check():
            import subprocess as sp
            try:
                out = sp.run(['tasklist', '/FI', 'IMAGENAME eq QQMusic.exe', '/NH'],
                             capture_output=True, text=True, timeout=5).stdout
                running = 'QQMusic.exe' in out
            except Exception:
                running = False
            self.root.after(0, self._update_qq_status, running)
        threading.Thread(target=_check, daemon=True).start()

    def _update_qq_status(self, running):
        if running:
            self.status_dot.configure(fg=C['green'])
            self.status_label.configure(text="QQ Music \u5df2\u8fde\u63a5", fg=C['green'])
        else:
            self.status_dot.configure(fg=C['red'])
            self.status_label.configure(text="QQ Music \u672a\u8fd0\u884c", fg=C['red'])

    # ─── 日志 ───
    def _log(self, msg, tag=''):
        self.log.configure(state='normal')
        self.log.insert('end', msg + '\n', tag)
        self.log.see('end')
        self.log.configure(state='disabled')

    def _log_safe(self, msg, tag=''):
        self.root.after(0, self._log, msg, tag)

    def _clear_log(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')

    # ─── 文件选择 ───
    def _browse_input(self):
        paths = filedialog.askopenfilenames(
            title="\u9009\u62e9 .mflac \u6587\u4ef6",
            filetypes=[("MFLAC files", "*.mflac"), ("All files", "*.*")])
        if paths:
            self.files = list(paths)
            self._update_file_label()

    def _browse_folder(self):
        d = filedialog.askdirectory(title="\u9009\u62e9\u5305\u542b .mflac \u6587\u4ef6\u7684\u6587\u4ef6\u5939")
        if d:
            self.files = sorted(str(p) for p in Path(d).rglob('*.mflac'))
            self._update_file_label()
            if not self.out_dir.get():
                self.out_dir.set(str(Path(d) / 'converted'))

    def _browse_output(self):
        d = filedialog.askdirectory(title="\u9009\u62e9\u8f93\u51fa\u76ee\u5f55")
        if d:
            self.out_dir.set(d)

    def _on_drop(self, event):
        raw = event.data
        paths = []
        if '{' in raw:
            import re
            paths = re.findall(r'\{([^}]+)\}', raw)
            remaining = re.sub(r'\{[^}]+\}', '', raw).strip()
            if remaining:
                paths.extend(remaining.split())
        else:
            paths = raw.split()
        mflac = [p for p in paths if p.lower().endswith('.mflac')]
        if mflac:
            self.files = mflac
        elif paths and os.path.isdir(paths[0]):
            self.files = sorted(str(p) for p in Path(paths[0]).rglob('*.mflac'))
        self._update_file_label()

    def _update_file_label(self):
        n = len(self.files)
        if n == 0:
            self.file_label.configure(text="  \u62d6\u62fd\u6587\u4ef6\u5230\u6b64\u5904\uff0c\u6216\u70b9\u51fb\u9009\u62e9\u6587\u4ef6/\u6587\u4ef6\u5939", fg=C['text3'])
            self.file_count_badge.configure(text="")
        elif n == 1:
            name = Path(self.files[0]).name
            if len(name) > 40:
                name = name[:37] + '...'
            self.file_label.configure(text=f"  {name}", fg=C['text'])
            self.file_count_badge.configure(text="1 \u4e2a\u6587\u4ef6")
        else:
            self.file_label.configure(text=f"  \u5df2\u9009\u62e9 {n} \u4e2a\u6587\u4ef6", fg=C['text'])
            self.file_count_badge.configure(text=f"{n} \u4e2a\u6587\u4ef6")
        # 自动设置输出目录
        if self.files and not self.out_dir.get():
            self.out_dir.set(str(Path(self.files[0]).parent))

    # ─── 主逻辑 ───
    def _start(self):
        if self.running:
            return
        if not self.files:
            self._log("\u672a\u9009\u62e9 .mflac \u6587\u4ef6", 'err')
            return
        out = self.out_dir.get().strip()
        if not out:
            self._log("\u8bf7\u8bbe\u7f6e\u8f93\u51fa\u76ee\u5f55", 'err')
            return

        self.running = True
        self._start_time = time.time()
        self.start_btn.set_disabled(True, "\u8f6c\u6362\u4e2d...")
        self.progress['value'] = 0
        self.progress['maximum'] = len(self.files)
        self.prog_label.configure(text="")

        threading.Thread(target=self._worker, args=(out,), daemon=True).start()

    def _worker(self, out_dir):
        os.makedirs(out_dir, exist_ok=True)
        fmt = self.fmt.get()
        embed_cover = self.cover_var.get()
        total = len(self.files)
        success = 0
        failed = 0

        self._log_safe(f"\u2500\u2500 {total} \u4e2a\u6587\u4ef6  |  \u683c\u5f0f: {fmt.upper()}  |  \u8f93\u51fa: {out_dir}", 'title')

        # Attach Frida
        self._log_safe("\u6b63\u5728\u8fde\u63a5 QQ Music ...", 'info')
        try:
            import frida
            self.session = frida.attach("QQMusic.exe")
            self.script = self.session.create_script(HOOK_JS)
            self.script.load()
            time.sleep(0.3)
            self._log_safe("\u8fde\u63a5\u6210\u529f\uff0cHook \u5df2\u52a0\u8f7d", 'ok')
        except Exception as e:
            self._log_safe(f"\u8fde\u63a5\u5931\u8d25: {e}", 'err')
            self._log_safe("\u8bf7\u786e\u4fdd QQ \u97f3\u4e50\u6b63\u5728\u8fd0\u884c\uff01", 'warn')
            self._finish(0, total)
            return

        temp_dir = tempfile.mkdtemp(prefix='mflac_ui_')

        for i, fpath in enumerate(self.files):
            fname = Path(fpath).name
            stem = Path(fpath).stem
            self._log_safe(f"\n[{i+1}/{total}] {fname}")

            # Decrypt
            temp_flac = os.path.join(temp_dir, stem + '.flac')
            try:
                src_bytes = list(fpath.encode('utf-16-le') + b'\x00\x00')
                result = self.script.exports_sync.decrypt(src_bytes, temp_dir)
                if not result or not result.get('ok'):
                    err = result.get('err', '?') if result else 'null'
                    self._log_safe(f"  \u89e3\u5bc6\u5931\u8d25: {err}", 'err')
                    failed += 1
                    self._progress_safe(i + 1, total)
                    continue
                dec_bin = os.path.join(temp_dir, 'dec_out.bin')
                if os.path.isfile(temp_flac):
                    os.remove(temp_flac)
                os.rename(dec_bin, temp_flac)
                self._log_safe(f"  \u89e3\u5bc6\u6210\u529f ({result['size']/1024/1024:.1f} MB)", 'ok')
            except Exception as e:
                self._log_safe(f"  \u89e3\u5bc6\u9519\u8bef: {e}", 'err')
                failed += 1
                self._progress_safe(i + 1, total)
                continue

            # Check header
            with open(temp_flac, 'rb') as f:
                magic = f.read(4)
            if magic == b'OggS':
                temp_ogg = temp_flac.replace('.flac', '.ogg')
                os.rename(temp_flac, temp_ogg)
                temp_flac = temp_ogg

            # Convert
            if fmt == 'flac':
                out_path = os.path.join(out_dir, stem + '.flac')
                shutil.copy2(temp_flac, out_path)
                self._log_safe(f"  \u5df2\u4fdd\u5b58: {Path(out_path).name}", 'ok')
                success += 1
            else:
                ext = 'm4a' if fmt == 'm4a' else 'mp3'
                out_path = os.path.join(out_dir, f"{stem}.{ext}")
                if fmt == 'm4a':
                    cmd = [FFMPEG, '-y', '-i', temp_flac, '-vn', '-c:a', 'alac',
                           '-map_metadata', '0', '-threads', '4', out_path]
                else:
                    cmd = [FFMPEG, '-y', '-i', temp_flac, '-vn', '-c:a', 'libmp3lame',
                           '-b:a', '320k', '-map_metadata', '0', '-threads', '4', out_path]
                rr = subprocess.run(cmd, capture_output=True, text=True)
                if rr.returncode == 0:
                    if embed_cover and fmt == 'm4a':
                        self._embed_cover(out_path, temp_flac)
                    self._log_safe(f"  \u8f93\u51fa: {Path(out_path).name}", 'ok')
                    success += 1
                else:
                    self._log_safe(f"  ffmpeg \u9519\u8bef: {rr.stderr[-200:]}", 'err')
                    failed += 1

            # Cleanup temp
            try:
                os.remove(temp_flac)
            except Exception:
                pass
            self._progress_safe(i + 1, total)

        # Cleanup
        try:
            self.session.detach()
        except Exception:
            pass
        shutil.rmtree(temp_dir, ignore_errors=True)

        elapsed = time.time() - self._start_time
        sep = '\u2500' * 50
        self._log_safe(f"\n{sep}", 'info')
        if failed == 0:
            self._log_safe(f"  \u5168\u90e8\u5b8c\u6210!  {success} \u4e2a\u6587\u4ef6\u6210\u529f  \u00b7  \u8017\u65f6 {elapsed:.1f}s", 'ok')
        else:
            self._log_safe(f"  \u5b8c\u6210: {success} \u6210\u529f / {failed} \u5931\u8d25  \u00b7  \u8017\u65f6 {elapsed:.1f}s", 'warn')
        self._log_safe(f"  \u8f93\u51fa\u76ee\u5f55: {out_dir}", 'info')
        self._finish(success, total)

    def _embed_cover(self, m4a_path, flac_path):
        try:
            from mutagen.flac import FLAC
            from mutagen.mp4 import MP4, MP4Cover
            flac = FLAC(flac_path)
            if not flac.pictures:
                return
            pic = flac.pictures[0].data
            audio = MP4(m4a_path)
            if audio.tags is None:
                audio.add_tags()
            img_fmt = MP4Cover.FORMAT_PNG if pic[:4] == b'\x89PNG' else MP4Cover.FORMAT_JPEG
            audio.tags['covr'] = [MP4Cover(pic, imageformat=img_fmt)]
            audio.save()
            self._log_safe("  \u5c01\u9762\u5df2\u5d4c\u5165", 'info')
        except Exception:
            pass

    def _progress_safe(self, val, total):
        def _do():
            self.progress.configure(value=val)
            pct = int(val / total * 100) if total else 0
            elapsed = time.time() - self._start_time
            self.prog_label.configure(text=f"{val}/{total}  ({pct}%)  {elapsed:.0f}s")
        self.root.after(0, _do)

    def _finish(self, success, total):
        def _do():
            self.running = False
            if success == total and total > 0:
                self.start_btn.set_bg(C['green'])
                self.start_btn.set_disabled(False, "\u5168\u90e8\u5b8c\u6210 \u2713")
                self.root.after(3000, lambda: (
                    self.start_btn.set_bg(C['accent']),
                    self.start_btn.set_disabled(False, "\u5f00\u59cb\u8f6c\u6362")
                ))
            else:
                self.start_btn.set_disabled(False, "\u5f00\u59cb\u8f6c\u6362")
            # 刷新 QQ Music 状态
            self._check_qqmusic()
        self.root.after(0, _do)

    def run(self):
        self.root.mainloop()


if __name__ == '__main__':
    App().run()
