# MFLAC Unlock

QQ Music `.mflac` 格式转换工具，将加密的 `.mflac` 文件还原为标准音频格式。

## 功能

- 转化 QQ Music 新版文件mflac格式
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

## 注意事项

- 仅用于个人已购音乐的格式备份
- 需要 QQ 音乐保持运行状态
- 支持非 ASCII（日文、中文等）文件路径
- 部分杀毒软件可能误报，添加信任即可

## License

MIT
