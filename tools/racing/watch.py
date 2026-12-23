"""One importer process only. Any change or unavailable watcher forces a full scan."""
import ctypes as C
from ctypes import wintypes as W
import atexit
import os

class Watch:
    def __init__(self,dirs):
        self.handles=[]
        if os.name!='nt':return
        k=C.WinDLL('kernel32',use_last_error=True)
        create=k.FindFirstChangeNotificationW
        create.argtypes=[W.LPCWSTR,W.BOOL,W.DWORD]
        create.restype=W.HANDLE
        self.wait=k.WaitForSingleObject
        self.wait.argtypes=[W.HANDLE,W.DWORD]
        self.wait.restype=W.DWORD
        self.release=k.FindCloseChangeNotification
        self.release.argtypes=[W.HANDLE]
        self.release.restype=W.BOOL
        for path in dirs:
            # Names, directories, attributes, size, last write and creation.
            h=create(str(path),True,0x5f)
            if not h or h==W.HANDLE(-1).value:
                self.close()
                return
            self.handles.append(h)
        atexit.register(self.close)
    def clean(self):
        return bool(self.handles) and all(self.wait(h,0)==258 for h in self.handles)
    def close(self):
        while self.handles:self.release(self.handles.pop())
