"""Verify the indexed FSP layout against independent game files."""
import scene
import bsr_fsp as F


def run():
    root = scene.ROOT/'!Backup_oem'/'Data'
    files = list(root.glob('Maps_*/*/Shadowmap*.fsp'))
    donor = 0
    for path in files:
        data = path.read_bytes()
        w,h,palette,indices = F.read_indexed(data)
        if path.parent.name.lower()!='real80':
            continue
        donor += 1
        assert palette==F.SHADOW_PALETTE
        assert F.encode_shadow(w,h,indices)==data
        try:
            F.read_indexed(data[:20]+data[1044:])
        except ValueError:
            pass
        else:
            raise AssertionError('Missing palette accepted')
    assert donor==6
    print(len(files),'indexed maps read,',donor,'byte-exact REAL80 roundtrips')


if __name__=='__main__':
    run()
