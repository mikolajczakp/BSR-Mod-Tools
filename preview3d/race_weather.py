"""Per-run environment selection. Only generated Real80 packages get overrides."""
from dataclasses import replace
import struct
import numpy as np
import environment as env
import scene
from bsr_crypto import xor_transform

# Display name -> editor preset, native slot, day/evening profile, snowfall.
COMMON = {
    'Słońce': ('Słonecznie (Sunny)','sunny',5,11,0),
    'Lekkie obłoki': ('Lekkie obłoki','sunny',0,10,0),
    'Zachmurzenie': ('Pochmurno (Cloudy)','cloudy',26,27,0),
    'Mgła': ('Gęsta mgła','cloudy',27,27,0),
    'Mokry tor': ('Mokry tor (Wet)','wet',17,21,0),
    'Deszcz': ('Deszcz (Rain)','rain',34,39,0),
    'Burza': ('Przed burzą','rain',40,41,0),
}
WINTER = {
    'Mroźne słońce': ('Mroźne słońce','sunny',8,12,0),
    'Zimowe zachmurzenie': ('Zimowe zachmurzenie','cloudy',25,27,0),
    'Śnieżna mgła': ('Śnieżna mgła','cloudy',27,27,0),
    'Mokry śnieg': ('Zimowe zachmurzenie','wet',17,18,0),
    'Lekki śnieg': ('Zimowe zachmurzenie','cloudy',24,25,1),
    'Umiarkowany śnieg': ('Zimowe zachmurzenie','cloudy',26,27,2),
    'Intensywny śnieg': ('Śnieżyca / Zamieć','cloudy',27,27,3),
}
SLOTS = ('sunny','rain','sunset','wet','cloudy')


def choices(season):
    if season not in env.SEASONS:
        raise ValueError('Nieznana pora roku')
    return WINTER if season=='Zima' else COMMON


def resolve(options):
    season,day,weather = options
    if day not in env.DAYTIMES or weather not in choices(season):
        raise ValueError('Nieprawidłowa kombinacja warunków')
    preset,slot,day_id,eve_id,snow = choices(season)[weather]
    evening = day=='Wieczór'
    if evening and slot=='sunny':
        slot='sunset'
    return preset,slot,eve_id if evening else day_id,snow


def settings(base,options):
    season,day,_ = options
    preset,slot,_,snow = resolve(options)
    result = env.apply_structured(base,season=season,daytime=day,weather_name=preset)
    wheels = 'snow' if season=='Zima' else 'wet' if slot in ('wet','rain') else {
        'Wiosna':'spring','Lato':'dry','Jesień':'autumn'}[season]
    if snow==2:
        result = replace(result,fog=51,clouds=65,power=round(result.power*.86))
    return replace(result,enabled=True,wheels=wheels)


def record(options):
    _,slot,idx,snow = resolve(options)
    data = scene.ROOT/'Data'
    source = data/'Tracks'/f'real80_weather_{slot}.bin'
    raw = bytearray(xor_transform(source.read_bytes(),0))
    table = xor_transform((data/'weather.bin').read_bytes(),0)
    if len(raw)!=1344 or len(table)!=47*2424 or struct.unpack_from('<I',raw,4)[0]!=SLOTS.index(slot):
        raise ValueError('Nieznany format pogody BSR')
    name = table[idx*2424:idx*2424+32].split(b'\0')[0]
    count = struct.unpack_from('<I',raw,764)[0]
    available = [raw[i:i+32].split(b'\0')[0] for i in range(768,768+count*32,32)]
    if not 1<=count<=18 or name not in available or not name:
        raise ValueError(f'Profil {idx} nie występuje w {slot}')
    struct.pack_into('<I',raw,764,1)
    raw[768:] = name.ljust(576,b'\0')
    info = dict(season=options[0],daytime=options[1],weather=options[2],native=slot,
                profile=name.decode('ascii'),snow=snow)
    return xor_transform(raw,0),info


def slot_record(data,slot):
    """Keep the menu's category and array length, even when overriding the race."""
    donor = scene.ROOT/'Data'/'Tracks'/f'real80_weather_{slot}.bin'
    original = xor_transform(donor.read_bytes(),0)
    if len(original)!=1344 or struct.unpack_from('<I',original,4)[0]!=SLOTS.index(slot):
        raise ValueError(f'Niepoprawna kategoria Real80 {slot}')
    count = struct.unpack_from('<I',original,764)[0]
    if not 1<=count<=18:
        raise ValueError('Niepoprawny rozmiar listy pogody')
    raw = bytearray(xor_transform(data,0))
    raw[:8] = original[:8]
    raw[764:768] = original[764:768]
    raw[768:] = (raw[768:800]*count).ljust(576,b'\0')
    return xor_transform(raw,0)


def publish(folder,options):
    data,info = record(options)
    for slot in SLOTS:
        (folder/f'real80_weather_{slot}.bin').write_bytes(slot_record(data,slot))
    (folder/'world_climate_v2.txt').write_bytes(b'2')
    # Explicit wetness avoids confusing the cloudy shadow map with rain.
    (folder/'world_climate.txt').write_text(
        f"{info['snow']} {int(info['native'] in ('wet','rain'))}",encoding='ascii')
    return info


def foliage(image,season,evergreen=False):
    """Keep cutouts intact. Bright, exposed edges catch more snow."""
    out = image.copy()
    rgb = out[:,:,:3].astype('f4')
    light = rgb @ np.array([.24,.63,.13],dtype='f4')
    if season=='Zima':
        alpha = image[:,:,3].astype('f4')/255.
        above = np.zeros_like(alpha)
        step = max(1,len(alpha)//100)
        above[step:] = alpha[:-step]
        cover = np.clip(.15+light/285.+.25*(1.-above),.14,.91)[:,:,None]
        if evergreen:
            # Frost at exposed tips and highlights, green in shaded branches.
            cover = np.clip((light-68)/108.+.55*(1.-above),0.,1.)
            cover = (.06+.88*cover*cover*(3.-2.*cover))[:,:,None]
            base = light[:,:,None]*[.37,.84,.59]+[5,12,8]
        else:
            base = light[:,:,None]*[.63,.8,.86]
        rgb = base*(1-cover)+cover*[221,234,244]
    elif season=='Jesień' and not evergreen:
        rgb = light[:,:,None]*[1.52,.72,.23]+[14,2,0]
    elif season=='Wiosna':
        rgb = rgb*[1.11,1.10,.91]+[8,5,0]
    out[:,:,:3] = np.clip(np.rint(rgb),0,255).astype('u1')
    return out


def dialog():
    from PySide6.QtWidgets import (QApplication,QDialog,QDialogButtonBox,QFormLayout,
                                   QComboBox,QCheckBox,QLabel)
    app = QApplication.instance() or QApplication([])
    win = QDialog()
    win.setWindowTitle('BSR · Warunki jazdy')
    form = QFormLayout(win)
    form.setContentsMargins(24,22,24,20)
    form.setSpacing(14)
    form.addRow(QLabel('<b>Warunki na trasie</b>'))
    original = QCheckBox('Użyj ustawień mapy i pogody z gry')
    original.setChecked(True)
    form.addRow(original)
    season,day,weather = QComboBox(),QComboBox(),QComboBox()
    season.addItems(env.SEASONS)
    day.addItems(list(env.DAYTIMES))
    season.setCurrentText('Zima')
    def populate():
        prev = weather.currentText()
        weather.clear()
        weather.addItems(list(choices(season.currentText())))
        weather.setCurrentText(prev)
    season.currentTextChanged.connect(populate)
    populate()
    for title,box in [('Pora roku',season),('Pora dnia',day),('Pogoda',weather)]:
        form.addRow(title,box)
        box.setDisabled(True)
        original.toggled.connect(box.setDisabled)
    info = QLabel('Własny wariant zastępuje pogodę Real80 na tej trasie.\nPierwsze przygotowanie może potrwać kilkadziesiąt sekund.')
    form.addRow(info)
    actions = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Ok).setText('Przygotuj i graj')
    actions.button(QDialogButtonBox.Cancel).setText('Anuluj')
    actions.accepted.connect(win.accept)
    actions.rejected.connect(win.reject)
    form.addRow(actions)
    if not win.exec():
        return False
    return None if original.isChecked() else (season.currentText(),day.currentText(),weather.currentText())
