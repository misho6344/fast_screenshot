# FastShot

FastShot is a small Windows desktop utility that captures your screen and sends the screenshot to a text or AI prompt field in your browser.

## How it works

1. Press **Comma ( , ) and Period ( . ) together**.
2. FastShot captures the screen and copies the image to the clipboard.
3. It switches to the first tab in an already-open browser window.
4. It looks for a suitable input field using Windows UI Automation.
5. It pastes the screenshot and, when the target field is recognized, submits it.

Pressing comma or period separately still types that character normally.

## Key features

- Global comma + period shortcut.
- Captures the full desktop across monitors.
- Uses the existing browser window, tabs, profile, and signed-in session.
- Uses Windows UI Automation instead of Chrome remote debugging.
- Supports accessible search, message, and AI prompt fields in compatible websites.
- Includes a system-tray menu for pausing, testing, viewing logs, and opening configuration.

## Requirements

- Windows 10 or Windows 11.
- Python 3.12 recommended.
- Google Chrome (or another supported Chromium-based browser) already open.
- The target website must expose its input field to Windows UI Automation.

## Run from source

Open PowerShell in the project folder and run:

```powershell
python -m pip install -r requirements.txt
pythonw.exe .\fastshot.pyw
```

If the global shortcut does not register, try running FastShot with the required Windows permissions.

## Notes

FastShot does not open Chrome, create a separate browser profile, or require a remote-debugging port. Website compatibility depends on whether its input field is accessible through Windows UI Automation. If a suitable field cannot be identified safely, FastShot may not be able to send the screenshot.

Configuration and diagnostic logs are stored in `%LOCALAPPDATA%\\FastShot`.

## License

No license has been specified yet.
