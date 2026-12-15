"""The PC's own volume through Windows Core Audio: read exactly, set exactly, read again. Volume keys and scripts change it blindly, and
once made JARVIS report a louder PC that had been at 100 % all along (15 Dec 2026). And what plays right now, as Windows lists it."""
import functools, json, os, subprocess
from ctypes import POINTER, HRESULT, c_float, c_void_p
from ctypes.wintypes import BOOL, DWORD
from . import uia


@functools.cache
def _interfaces():
    """The few Core Audio interfaces needed, in their fixed method order. Built on first use: importing comtypes starts COM on the thread."""
    from comtypes import COMMETHOD, GUID, IUnknown

    def skip(*names):  # methods JARVIS doesn't call still take their place in the table
        return [COMMETHOD([], HRESULT, n) for n in names]

    class Volume(IUnknown):  # IAudioEndpointVolume
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [*skip("Register", "Unregister", "GetChannelCount", "SetLevel"),
                     COMMETHOD([], HRESULT, "SetScalar", (["in"], c_float), (["in"], c_void_p)), *skip("GetLevel"),
                     COMMETHOD([], HRESULT, "GetScalar", (["out"], POINTER(c_float))),
                     *skip("SetChannelLevel", "SetChannelScalar", "GetChannelLevel", "GetChannelScalar"),
                     COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL), (["in"], c_void_p)),
                     COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL)))]

    class Device(IUnknown):  # IMMDevice
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID)), (["in"], DWORD), (["in"], c_void_p),
                               (["out"], POINTER(POINTER(IUnknown))))]

    class Devices(IUnknown):  # IMMDeviceEnumerator
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [*skip("EnumAudioEndpoints"), COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD), (["in"], DWORD),
                                                            (["out"], POINTER(POINTER(Device))))]
    return Volume, Devices


def _volume():
    """The volume of the speakers or headphones in use right now: asked for each time, since the user may switch between them."""
    comtypes = uia.com()
    Volume, Devices = _interfaces()
    try:
        devices = comtypes.CoCreateInstance(comtypes.GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), Devices, comtypes.CLSCTX_ALL)
        return devices.GetDefaultAudioEndpoint(0, 1).Activate(Volume._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(Volume)
    except comtypes.COMError as e:
        raise OSError("Windows has no working sound output (no speakers or headphones)") from e


# Windows' own list of players (the one its volume popup shows): each says whether it plays, and takes a plain pause or play, while the
# keyboard's play/pause key turns a paused video on again. Through PowerShell, which can reach it without another package.
PLAYER = r"""
$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); [void]$task.Wait(3000); $task.Result }
$managers = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$facts = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType = WindowsRuntime]
$manager = Await ($managers::RequestAsync()) $managers
function Now {
    $all = @($manager.GetSessions() | ForEach-Object { try { @{ s = $_; status = [string]$_.GetPlaybackInfo().PlaybackStatus
        title = ((Await ($_.TryGetMediaPropertiesAsync()) $facts).Title -replace '\s+', ' ').Trim() } } catch {} })
    if ($env:JARVIS_TITLE) { $all = @($all | Where-Object { $_.title -and $env:JARVIS_TITLE.Contains($_.title) }) }
    $playing = @($all | Where-Object { $_.status -eq 'Playing' })
    if ($playing.Count) { return $playing[0] }
    $last = $manager.GetCurrentSession()
    $its = @($all | Where-Object { $last -and $_.s.SourceAppUserModelId -eq $last.SourceAppUserModelId })
    if ($its.Count) { $its[0] } elseif ($all.Count) { $all[0] }
}
$was = Now; $now = $was
if ($was -and $env:JARVIS_DO) {
    $plays = $was.status -eq 'Playing'
    if ($env:JARVIS_DO -eq 'pause' -and $plays) { [void](Await ($was.s.TryPauseAsync()) ([bool])) }
    if ($env:JARVIS_DO -eq 'resume' -and -not $plays) { [void](Await ($was.s.TryPlayAsync()) ([bool])) }
    if ($env:JARVIS_DO -eq 'next') { [void](Await ($was.s.TrySkipNextAsync()) ([bool])) }
    foreach ($i in 1..12) {
        Start-Sleep -Milliseconds 250
        $now = if ($env:JARVIS_DO -eq 'next') { Now } else { @{ title = $was.title; status = [string]$was.s.GetPlaybackInfo().PlaybackStatus } }
        $done = switch ($env:JARVIS_DO) { 'pause' { $now.status -ne 'Playing' } 'resume' { $now.status -eq 'Playing' } 'next' { $now -and $now.title -ne $was.title } }
        if ($done) { break }
    }
}
ConvertTo-Json -Compress @("$($was.status)|$($was.title)", "$($now.status)|$($now.title)")
"""


def player(do="", title=""):
    """((status, title) before, (status, title) after) of what plays on this PC, or played last; status 'Playing', 'Paused'…, '' when there is
    no player. do: pause, resume or next. title: only a player whose title is part of this (a browser window's title has its video's)."""
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PLAYER], capture_output=True, text=True, encoding="utf-8",
                         timeout=20, env={**os.environ, "JARVIS_DO": do, "JARVIS_TITLE": title}, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        before, after = json.loads(out.stdout)
    except ValueError as e:
        raise OSError("Windows does not tell what is playing") from e
    return tuple(before.split("|", 1)), tuple(after.split("|", 1))


def read():
    """(volume in percent, whether it is muted)."""
    v = _volume()
    return round(v.GetScalar() * 100), bool(v.GetMute())


def write(percent=None, muted=None):
    v = _volume()
    if percent is not None:
        v.SetScalar(percent / 100, None)
    if muted is not None:
        v.SetMute(muted, None)
