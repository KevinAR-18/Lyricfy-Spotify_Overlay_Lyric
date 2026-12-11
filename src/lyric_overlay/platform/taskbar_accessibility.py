"""Non-blocking, cached UI Automation lookup for Windows 11 taskbar controls.

Uses native in-process COM IUIAutomation via ctypes (zero child processes) with
a filtered Button-control condition, falling back to PowerShell only if COM
initialization fails.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time

_CACHE_TTL_SUCCESS_SECONDS = 30.0
_CACHE_TTL_EMPTY_SECONDS = 15.0

_cache: dict[int, tuple[float, list[dict] | None]] = {}
_pending: set[int] = set()
_lock = threading.Lock()


def invalidate_controls(hwnd: int | None = None) -> None:
    """Clear cached accessibility bounds (e.g. after monitor or DPI change)."""
    with _lock:
        if hwnd is None:
            _cache.clear()
        else:
            _cache.pop(hwnd, None)


def cached_controls(hwnd: int) -> list[dict] | None:
    """Return the last result immediately; native accessibility runs off the UI thread."""
    now = time.monotonic()
    with _lock:
        stamp, result = _cache.get(hwnd, (0.0, None))
        ttl = _CACHE_TTL_SUCCESS_SECONDS if result else _CACHE_TTL_EMPTY_SECONDS
        if hwnd not in _pending and (stamp == 0.0 or now - stamp > ttl):
            _pending.add(hwnd)
            threading.Thread(target=_query, args=(hwnd,), daemon=True).start()
        return result


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _COINIT_MULTITHREADED = 0x0
    _CLSCTX_INPROC_SERVER = 0x1
    _TREE_SCOPE_DESCENDANTS = 0x4
    _UIA_CONTROL_TYPE_PROPERTY_ID = 30003
    _UIA_BUTTON_CONTROL_TYPE_ID = 50000
    _VT_I4 = 3
    _START_AUTOMATION_IDS = frozenset({"StartButton", "Start"})

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _VARIANT_I4(ctypes.Structure):
        _fields_ = [
            ("vt", wintypes.WORD),
            ("wReserved1", wintypes.WORD),
            ("wReserved2", wintypes.WORD),
            ("wReserved3", wintypes.WORD),
            ("lVal", ctypes.c_long),
            ("_pad", ctypes.c_byte * (12 if ctypes.sizeof(ctypes.c_void_p) == 8 else 4)),
        ]

    def _guid(d1: int, d2: int, d3: int, d4: tuple[int, ...]) -> _GUID:
        return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))

    # CLSID_CUIAutomation {ff48dba4-60ef-4201-aa87-54103eef594e}
    _CLSID_CUIAUTOMATION = _guid(0xFF48DBA4, 0x60EF, 0x4201, (0xAA, 0x87, 0x54, 0x10, 0x3E, 0xEF, 0x59, 0x4E))
    # IID_IUIAutomation {30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}
    _IID_IUIAUTOMATION = _guid(0x30CBE57D, 0xD9D0, 0x452A, (0xAB, 0x13, 0x7A, 0xC5, 0xAC, 0x48, 0x25, 0xEE))

    _OLE32 = ctypes.windll.ole32
    _OLE32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _OLE32.CoInitializeEx.restype = ctypes.c_long
    _OLE32.CoUninitialize.argtypes = []
    _OLE32.CoUninitialize.restype = None
    _OLE32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _OLE32.CoCreateInstance.restype = ctypes.c_long

    _OLEAUT32 = ctypes.windll.oleaut32
    _OLEAUT32.SysFreeString.argtypes = [ctypes.c_void_p]
    _OLEAUT32.SysFreeString.restype = None

    _COM_RELEASE = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    _UIA_ELEMENT_FROM_HANDLE = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)
    )
    _UIA_CREATE_PROPERTY_CONDITION = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_int, _VARIANT_I4, ctypes.POINTER(ctypes.c_void_p)
    )
    _ELEM_FIND_ALL = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    )
    _ELEM_GET_AUTOMATION_ID = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    )
    _ELEM_GET_IS_OFFSCREEN = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL)
    )
    _ELEM_GET_BOUNDING_RECT = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)
    )
    _ARR_GET_LENGTH = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)
    )
    _ARR_GET_ELEMENT = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
    )

    def _vtable_entry(com_ptr: ctypes.c_void_p, index: int):
        vtable_addr = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        return ctypes.cast(vtable_addr, ctypes.POINTER(ctypes.c_void_p))[index]

    def _release(com_ptr: ctypes.c_void_p | None) -> None:
        if com_ptr and com_ptr.value:
            _COM_RELEASE(_vtable_entry(com_ptr, 2))(com_ptr)

    def _query_uia_com(hwnd: int) -> list[dict] | None:
        hr_init = _OLE32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        # S_OK (0) or S_FALSE (1) require matching CoUninitialize; RPC_E_CHANGED_MODE does not.
        should_uninit = hr_init in (0, 1)
        if hr_init < 0 and hr_init != -2147417850:  # RPC_E_CHANGED_MODE
            return None

        uia = ctypes.c_void_p()
        root = ctypes.c_void_p()
        cond = ctypes.c_void_p()
        arr = ctypes.c_void_p()
        try:
            hr = _OLE32.CoCreateInstance(
                ctypes.byref(_CLSID_CUIAUTOMATION),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(_IID_IUIAUTOMATION),
                ctypes.byref(uia),
            )
            if hr < 0 or not uia.value:
                return None

            # IUIAutomation::ElementFromHandle (vtable slot 6)
            hr = _UIA_ELEMENT_FROM_HANDLE(_vtable_entry(uia, 6))(
                uia, wintypes.HWND(int(hwnd)), ctypes.byref(root)
            )
            if hr < 0 or not root.value:
                return None

            # IUIAutomation::CreatePropertyCondition (vtable slot 23)
            var = _VARIANT_I4()
            var.vt = _VT_I4
            var.lVal = _UIA_BUTTON_CONTROL_TYPE_ID
            hr = _UIA_CREATE_PROPERTY_CONDITION(_vtable_entry(uia, 23))(
                uia, _UIA_CONTROL_TYPE_PROPERTY_ID, var, ctypes.byref(cond)
            )
            if hr < 0 or not cond.value:
                return None

            # IUIAutomationElement::FindAll (vtable slot 6)
            hr = _ELEM_FIND_ALL(_vtable_entry(root, 6))(
                root, _TREE_SCOPE_DESCENDANTS, cond, ctypes.byref(arr)
            )
            if hr < 0 or not arr.value:
                return None

            # IUIAutomationElementArray::get_Length (slot 3) & GetElement (slot 4)
            length = ctypes.c_int(0)
            if _ARR_GET_LENGTH(_vtable_entry(arr, 3))(arr, ctypes.byref(length)) < 0:
                return None

            get_element = _ARR_GET_ELEMENT(_vtable_entry(arr, 4))
            items: list[dict] = []
            for idx in range(length.value):
                elem = ctypes.c_void_p()
                if get_element(arr, idx, ctypes.byref(elem)) < 0 or not elem.value:
                    continue
                try:
                    # IUIAutomationElement::get_CurrentIsOffscreen (slot 38)
                    is_offscreen = wintypes.BOOL(0)
                    if _ELEM_GET_IS_OFFSCREEN(_vtable_entry(elem, 38))(elem, ctypes.byref(is_offscreen)) < 0:
                        continue
                    if is_offscreen.value:
                        continue

                    # IUIAutomationElement::get_CurrentBoundingRectangle (slot 43)
                    rect = wintypes.RECT()
                    if _ELEM_GET_BOUNDING_RECT(_vtable_entry(elem, 43))(elem, ctypes.byref(rect)) < 0:
                        continue
                    if rect.right <= rect.left or rect.bottom <= rect.top:
                        continue

                    # IUIAutomationElement::get_CurrentAutomationId (slot 29)
                    bstr = ctypes.c_void_p()
                    auto_id = ""
                    if _ELEM_GET_AUTOMATION_ID(_vtable_entry(elem, 29))(elem, ctypes.byref(bstr)) >= 0 and bstr.value:
                        try:
                            auto_id = ctypes.wstring_at(bstr.value)
                        finally:
                            _OLEAUT32.SysFreeString(bstr)

                    items.append({
                        "start": auto_id in _START_AUTOMATION_IDS,
                        "left": int(rect.left),
                        "top": int(rect.top),
                        "right": int(rect.right),
                        "bottom": int(rect.bottom),
                    })
                finally:
                    _release(elem)
            return items
        except (OSError, ValueError):
            return None
        finally:
            _release(arr)
            _release(cond)
            _release(root)
            _release(uia)
            if should_uninit:
                _OLE32.CoUninitialize()
else:
    def _query_uia_com(hwnd: int) -> list[dict] | None:
        del hwnd
        return None


def _query_powershell(hwnd: int) -> list[dict] | None:
    script = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]HWND_VALUE)
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Button
)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$items = @()
foreach ($el in $all) {
    try {
        $c = $el.Current
        $r = $c.BoundingRectangle
        if ($c.IsOffscreen -or $r.Width -le 0 -or $r.Height -le 0) { continue }
        $id = $c.AutomationId
        $isStart = $id -match '^(StartButton|Start)$'
        $items += @{ start=$isStart; left=$r.Left; top=$r.Top; right=$r.Right; bottom=$r.Bottom }
    } catch {}
}
ConvertTo-Json -InputObject @($items) -Compress
""".replace("HWND_VALUE", str(int(hwnd)))
    try:
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode == 0:
            data = json.loads(completed.stdout.decode("utf-8-sig"))
            if isinstance(data, list):
                return data
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def _query(hwnd: int) -> None:
    result = _query_uia_com(hwnd)
    if result is None:
        result = _query_powershell(hwnd)
    with _lock:
        _cache[hwnd] = (time.monotonic(), result)
        _pending.discard(hwnd)
