"""Native file and folder picker. No browser uploads or directory enumeration."""

import sys


def pick(mode, title):
    if sys.platform == "win32":
        return _windows(mode, title)
    from tkinter import Tk, filedialog

    with_root = Tk()
    with_root.withdraw()
    try:
        if mode == "zip":
            return filedialog.askopenfilename(title=title, filetypes=[("ZIP", "*.zip")])
        return filedialog.askdirectory(title=title, mustexist=True)
    finally:
        with_root.destroy()


def _windows(mode, title):
    import ctypes as c
    import os
    from uuid import UUID

    ptr = c.c_void_p
    ole = c.OleDLL("ole32")
    ole.CoInitializeEx(None, 2)  # apartment threaded
    dialog, item, result = ptr(), ptr(), ptr()

    def method(obj, slot, *types):
        table = c.cast(obj, c.POINTER(c.POINTER(ptr))).contents
        return c.WINFUNCTYPE(c.HRESULT, ptr, *types)(table[slot])

    try:
        clsid = UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le
        iid = UUID("d57c7288-d4ad-4768-be02-9d969532d960").bytes_le
        ole.CoCreateInstance(clsid, None, 1, iid, c.byref(dialog))
        options = c.c_uint()
        method(dialog, 10, ptr)(dialog, c.byref(options))
        flags = 0x40 | 0x8 | 0x02000000  # file system, no chdir, don't add to recent
        if mode == "zip":
            filters = (c.c_wchar_p * 2)("ZIP", "*.zip")
            method(dialog, 4, c.c_uint, ptr)(dialog, 1, filters)
        else:
            flags |= 0x20  # FOS_PICKFOLDERS
        method(dialog, 9, c.c_uint)(dialog, options.value | flags)
        method(dialog, 17, c.c_wchar_p)(dialog, title)
        table = c.cast(dialog, c.POINTER(c.POINTER(ptr))).contents
        show = c.WINFUNCTYPE(c.c_long, ptr, ptr)(table[3])
        hr = show(dialog, int(os.getenv("LUMASORT_HWND", "0")))
        if hr == -2147023673:  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
            return ""
        if hr < 0:
            raise c.WinError(hr)
        method(dialog, 20, ptr)(dialog, c.byref(item))
        method(item, 5, c.c_uint, ptr)(item, 0x80058000, c.byref(result))
        return c.wstring_at(result)
    finally:
        if result:
            c.windll.ole32.CoTaskMemFree(result)
        for obj in (item, dialog):
            if obj:
                method(obj, 2)(obj)
        c.windll.ole32.CoUninitialize()
