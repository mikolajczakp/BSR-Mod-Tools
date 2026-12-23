"""5Z.2. Small menu-independent weather assets, never written into Data."""
import logging
import struct


KEYS = ('real80','de_sluis')

ALL = KEYS + ('baanbreker','evmc','mach','velodrome','kzs','zwolle')

def prepare(game, weather, options, write, expanded=False):
    keys = ALL if expanded else KEYS
    folder = game/'Jobs'/'OEM5Z2'
    folder.mkdir(exist_ok=True)
    records = {}
    manifest = []
    for season in range(4):
        for day in range(2):
            for number in range(8 if season==3 else 7):
                tag = f'{season}{day}{number}'
                choice = options(tag)
                _, slot, idx, snow = weather.resolve(choice)
                if idx not in records:
                    _, info = weather.record(choice)
                    name = info['profile']
                    records[idx] = (slot,name)
                if slot != records[idx][0]:
                    raise ValueError(choice)
                manifest.append(f'{tag} {slot} {idx} {snow} {records[idx][1]}')
    # Use the editor's existing BSR asset codec. Retain all local material
    # replacements, category, list length and weights. Only narrow the names.
    codec = weather.xor_transform
    for key in keys:
        for idx,(slot,name) in records.items():
            # Zwolle has one native descriptor. Preserve its category and
            # local references, selecting a name from global weather.bin.
            if key=='zwolle':
                slot='sunny'
            source = game/'Data'/'Tracks'/f'{key}_weather_{slot}.bin'
            raw = codec(source.read_bytes(),0)
            count = struct.unpack_from('<I',raw,764)[0]
            if len(raw)!=1344 or not 1<=count<=18 or struct.unpack_from('<I',raw,4)[0]!=weather.SLOTS.index(slot):
                raise ValueError(source)
            names = [raw[i:i+32].split(bytes(1))[0] for i in range(768,768+count*32,32)]
            if key=='zwolle':
                if names != [b'full_sunny_winter']:
                    raise ValueError(source)
            elif name.encode('ascii') not in names:
                raise ValueError((source,name))
            data = raw[:768]+(name.encode('ascii').ljust(32,bytes(1))*count).ljust(576,bytes(1))
            dst = folder/f'{key}_{idx}.bin'
            out = codec(data,0)
            if not dst.exists() or dst.read_bytes()!=out:
                write(dst,out)
            if codec(dst.read_bytes(),0)!=data:
                raise ValueError(dst)
    write(folder/'profiles.tsv', ('\n'.join(manifest)+'\n').encode('ascii'))
    logging.info('5Z2 ready tracks=%s options=%d assets=%d', keys,len(manifest),len(keys)*len(records))

def report(game):
    try:
        for line in (game/'bsrlog.txt').read_text(errors='replace').splitlines():
            if 'Using weather config' in line or 'Loaded track weather file' in line:
                logging.info('5Z2 engine %s',line[:200])
    except OSError as exc:
        logging.warning('5Z2 bsrlog unavailable %s',exc)
