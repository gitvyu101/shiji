# shiji
shijisama  agi god

## ShijiPet · 时寂桌宠

原创离线 Windows 桌宠。Q 版时寂保留银灰猫耳、粉色内耳、异色瞳、深色裙装、停摆怀表和折伞。

日常互动和右键菜单见 `START_HERE.md`。

### 从源码运行

在这个目录打开终端，执行以下命令。建议使用 Python 3.12 x64。

```powershell
python -m pip install -r requirements.txt
python main.py
```

### 构建 Windows EXE

```powershell
python build_exe.py
```

程序输出在 `dist/v0.6/ShijiPet.exe`。`ShijiPet.spec` 选择应用所需的 Qt Windows 平台、样式、运行时库和角色素材。

### 资源

| 文件 | 用途 |
|---|---|
| `assets/chibi_idle.png` | 待机 |
| `assets/chibi_blink.png` | 眨眼，和待机帧共用轮廓 |
| `assets/chibi_happy.png` | 挥手打招呼 |
| `assets/chibi_sleep.png` | 坐着打盹 |
| `assets/chibi_drag.png` | 被拿起 |
| `assets/chibi_blush.png` | 摸头脸红（按需惰性加载） |
| `assets/chibi_focus.png` | 专注伴学（按需惰性加载） |
| `assets/chibi_yawn.png` | 睡前哈欠（按需惰性加载） |
| `assets/chibi_stretch.png` | 醒后伸懒腰（按需惰性加载） |
| `assets/chibi_icon.png`、`assets/shijipet.ico` | 系统托盘头像和 EXE 图标 |

两套立绘都使用透明 PNG。右键「立绘」可切换，程序会记住上次选择，并在内存中只保留当前立绘的动作素材。窗口只保留当前显示尺寸的一套缩放缓存。待机以较低频率刷新，挥手、拿起和落地时提高刷新率。隐藏和减少动态会暂停刷新计时器。

### 回归检查

```powershell
python qa/behavior_test.py
python qa/desktop_regression.py --require-chibi --rounds 1000
```

第一个脚本检查配置、资源和基本状态。第二个脚本覆盖绘制、点按、拖动、菜单、托盘恢复与反复互动期间的对象和内存占用。
