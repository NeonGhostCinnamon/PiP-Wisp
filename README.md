<div align="center">

<img src="images/readme/header.svg" alt="PiP-Wisp: picture-in-picture for any window" width="100%">

<br><br>

<a href="https://github.com/NeonGhostCinnamon/PiP-Wisp/releases/latest/download/PiP-Wisp-Setup.exe"><img src="images/readme/btn-download.svg" alt="Download for Windows" height="46"></a>&nbsp;
<a href="https://github.com/NeonGhostCinnamon/WillOPlugins"><img src="images/readme/btn-plugins.svg" alt="All my plugins" height="46"></a>&nbsp;
<a href="https://discord.gg/9Zgb3xyNst"><img src="images/readme/btn-discord.svg" alt="Join the Discord" height="46"></a>

</div>

## Usage

I made PiP-Wisp for my own use, but figured I might as well share it. It's a small, focused tool: pick a window and keep a live picture of it on top of everything else.

<div align="center">
<img src="images/readme/screenshot.png" alt="PiP-Wisp control panel mirroring a window" width="90%">
</div>

## Description

PiP-Wisp mirrors any open window in a small, always-on-top picture. The picture is drawn by Windows itself, so it stays smooth and costs very little CPU. Cropping and resizing only change the picture, never the original window.

<details>
<summary><b>More details and settings</b></summary>
<br>

- **Any window**: pick from a searchable list of open windows. The picture follows that window, including when it's resized.
- **Many PiPs**: open as many pictures as you like. Each has its own window, size and name, and you switch between them with its button in the **PiPs** card. Rename a PiP in the same card so you can tell them apart.
- **Move and resize**: drag the picture to move it. Drag a corner to resize it. By default, hold **Shift** to keep the shape, **Alt** to resize from the centre and **Ctrl** to crop instead of scale. You can change these keys in **Settings > Controls**.
- **Zoom**: the **−10%** and **+10%** buttons, **Ctrl + mouse wheel** (the key can be changed), or a typed width and height.
- **Crop**: press **Crop**, drag a box over the picture and press **Apply crop**. **Reset** shows the whole window again.
- **Close a PiP**: move the pointer over a picture and an **X** appears in its top-right corner. It fades out a second after you move away.
- **Show picture**: hide the picture without losing the selection.
- **Always on top**: keep the picture above other windows.
- **Click-through**: clicks go through the picture to whatever is underneath.
- **Forward clicks**: clicks on the picture are sent to the program it shows.
- **Right-click menu**: the same actions, close to the picture.
- **Tray icon**: minimise hides the panel to the tray. Click the tray icon to bring it back. Closing the panel asks you to confirm, and you can turn that off.
- **Start with Windows**: under **Settings > Panel**, PiP-Wisp can open to the tray when you sign in.
- **Themes**: **Cinnamon**, **Dark** and **Light**, or make your own in the **Theme** tab. Dark and Light use the accent colour set in your Windows settings.

</details>

## How to install

1. Download **PiP-Wisp-Setup.exe** from the [latest release](https://github.com/NeonGhostCinnamon/PiP-Wisp/releases/latest).
2. Run it and click **Yes** to install for your Windows account. No administrator rights are needed.
3. PiP-Wisp opens straight away. Find it later in the Start menu.

> Windows may show a "Windows protected your PC" warning, because the program isn't code-signed. Click **More info**, then **Run anyway**.

To remove it, open **Settings > Apps > Installed apps**, find **PiP-Wisp** and choose **Uninstall**.

## How to use

1. Click **Select window** and pick the window to show. Use **+ New PiP** for another picture.
2. Drag the picture where you want it.
3. Adjust the size, crop, and the switches under **Display**.
4. Change the look in the **Theme** tab, and the controls and startup options in **Settings**.

## Building from source

You need Windows 10 or 11 and Python 3 with tkinter.

```powershell
python -m pip install pyinstaller
python -m PyInstaller PiP-Wisp.spec
powershell -ExecutionPolicy Bypass -File installer\build-installer.ps1
```

The exe lands in `dist\PiP-Wisp.exe` and the setup program in `dist\PiP-Wisp-Setup.exe`.

## AI Disclosure

This program was written and tested with the help of AI.

<br>

<div align="center">
<img src="images/readme/footer.svg" alt="Will-o-Cinnamon" width="100%">
<br>
<sub><a href="https://ko-fi.com/willocinnamon">Support me on Ko-fi</a></sub>
</div>
