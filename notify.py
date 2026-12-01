import os
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

# Windows PowerShell 5.1 can raise a native toast without extra modules. The toast XML is built
# here and passed through an environment variable, so text never becomes part of the script.
SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:STUDIO_TOAST)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe').Show($toast)
"""


def toast_xml(title, text, open_path=None):
    # Clicking the toast opens open_path (a folder or file) through its file:// address.
    launch = ""
    if open_path:
        launch = f' activationType="protocol" launch={quoteattr(Path(open_path).resolve().as_uri())}'
    return (f"<toast{launch}><visual><binding template=\"ToastGeneric\">"
            f"<text>{escape(title)}</text><text>{escape(text)}</text></binding></visual></toast>")


def notify(title, text, open_path=None):
    env = dict(os.environ, STUDIO_TOAST=toast_xml(title, text, open_path))
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        pass
