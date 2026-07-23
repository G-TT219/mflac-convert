# MFLAC Unlock

QQ Music `.mflac` 解密 & 格式转换工具。通过 Frida 动态调用 QQ 音乐自身的解密模块，将加密的 `.mflac` 文件还原为标准音频格式。

## 功能

- 解密 QQ Music 新版 QMCv2 / musicex 加密格式
- 输出 M4A (ALAC 无损) / MP3 320kbps / FLAC
- 自动嵌入专辑封面
- 保留原始元数据标签
- 批量转换
- 支持拖放文件
- 深色主题 GUI

## 使用方法

### GUI（推荐）

1. 确保 QQ 音乐客户端正在运行（已登录）
2. 运行 `MFLAC_Unlock.exe`（或 `python mflac_unlock_gui.py`）
3. 选择 `.mflac` 文件或文件夹
4. 设置输出目录和格式
5. 点击"开始转换"

### CLI

```bash
python mflac_decrypt.py "C:\path\to\song.mflac"
```

## 依赖

- Python 3.9+
- [frida](https://pypi.org/project/frida/) (`pip install frida`)
- [mutagen](https://pypi.org/project/mutagen/) (`pip install mutagen`)
- [ffmpeg](https://ffmpeg.org/) (需在 PATH 中或修改脚本内路径)
- QQ 音乐 PC 客户端（运行中）

## 文件说明

| 文件 | 说明 |
|------|------|
| `mflac_unlock_gui.py` | GUI 版主程序 |
| `mflac_decrypt.py` | CLI 版（Frida hook） |
| `mflac2ipod.py` | 纯算法版（仅支持旧版 QTag 格式） |
| `release/MFLAC_Unlock.exe` | 打包好的 Windows 可执行文件 |

## 原理

新版 QQ 音乐的 `.mflac` 文件使用 per-file EKey + RC4 流加密，且 EKey 存储在加密的本地数据库中，无法直接提取。本工具通过 Frida 注入 QQ 音乐进程，直接调用 `QQMusicCommon.dll` 中的 `EncAndDesMediaFile` 类完成解密，绕过了密钥提取的问题。

## 注意事项

- 仅用于个人已购音乐的格式备份
- 需要 QQ 音乐保持运行状态
- 支持非 ASCII（日文、中文等）文件路径
- exe 打包自 PyInstaller，部分杀毒软件可能误报

## License

MIT
