"""One editor per detected crossing, saved on the layout's existing crossings list."""
from PySide6.QtWidgets import QWidget,QGridLayout,QLabel,QComboBox,QDoubleSpinBox
import scene


class Crossings(QWidget):
    def __init__(self,ed):
        super().__init__()
        self.ed = ed
        grid = QGridLayout(self)
        grid.setContentsMargins(0,0,0,0)
        self.pick,self.mode,self.upper = QComboBox(),QComboBox(),QComboBox()
        self.mode.addItems(['Most','Jeden poziom'])
        self.clear,self.ramp = QDoubleSpinBox(),QDoubleSpinBox()
        for box,lo,hi,step in [(self.clear,.8,10,.1),(self.ramp,0,90,1)]:
            box.setRange(lo,hi)
            box.setSingleStep(step)
            box.setKeyboardTracking(False)
            box.setSuffix(' m')
        self.ramp.setSpecialValueText('Auto')
        self.clear.setToolTip('Minimum pod spodem pomostu grubości 0,30 m. Siatka zostanie sprawdzona przed zapisem.')
        self.ramp.setToolTip('Długość jednego najazdu. Edytor może go wydłużyć do 90 m ze względu na nachylenie.')
        grid.addWidget(self.pick,0,0,1,2)
        for i,(name,w) in enumerate([('Typ',self.mode),('Górą',self.upper),('Min. prześwit',self.clear),('Najazd',self.ramp)],1):
            grid.addWidget(QLabel(name),i,0)
            grid.addWidget(w,i,1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName('hint')
        grid.addWidget(self.note,5,0,1,2)
        self.pick.activated.connect(self.select)
        self.mode.activated.connect(self.commit)
        self.upper.activated.connect(self.commit)
        self.clear.valueChanged.connect(self.commit)
        self.ramp.valueChanged.connect(self.commit)
        self.items = []
        self.index = 0

    def select(self,i):
        self.index = i
        self.refresh()
        self.ed.board.update()

    def refresh(self):
        axis = self.ed.chart.axis
        self.items = getattr(axis,'crossings',[])
        self.pick.clear()
        if not self.items:
            self.setVisible(False)
            return
        self.setVisible(True)
        self.index = min(self.index,len(self.items)-1)
        for i,c in enumerate(self.items,1):
            name = 'Most' if c.mode=='most' else 'Skrzyżowanie'
            self.pick.addItem(f'{i} · {name} · {c.s1:.0f} / {c.s2:.0f} m')
        self.pick.setCurrentIndex(self.index)
        c = self.items[self.index]
        row = scene.v1.crossing_entry(self.ed.state.layout,c)
        bridge = c.mode=='most'
        self.mode.setCurrentIndex(0 if bridge else 1)
        self.upper.clear()
        for s in (c.s1,c.s2):
            i = self.ed.corridor.interval(s)
            self.upper.addItem(f'{i+1} → {(i+1)%len(axis.knot_s)+1}  ·  {s:.0f} m')
        self.upper.setCurrentIndex(c.upper)
        self.upper.setEnabled(bridge)
        for box,k,v in [(self.clear,'clearance',.8),(self.ramp,'ramp',0)]:
            box.blockSignals(True)
            box.setValue(row.get(k,v))
            box.setEnabled(bridge)
            box.blockSignals(False)
        s,t = (c.s1,c.s2) if c.upper==0 else (c.s2,c.s1)
        if bridge:
            gap = axis.z(s)-axis.z(t)-scene.v1.DECK_T
            ramp = next((r for centre,_,r,_ in axis.patches if centre==s),None)
            extra = f' Najazd {ramp:.1f} m.' if ramp else ' Wystarcza profil bazowy.'
            self.note.setText(f'Prześwit w osi {gap:.2f} m.'+extra+' Przy zapisie sprawdzę cały pomost.')
        else:
            self.note.setText('Wspólna jezdnia. Płoty kończą się przed skrzyżowaniem.')

    def commit(self,*_):
        if not self.items:
            return
        c = self.items[self.index]
        layout = self.ed.state.layout
        old = scene.v1.crossing_entry(layout,c)
        rows = [r for r in layout.crossings if r is not old]
        rows.append(dict(old,a=c.a,b=c.b,exact=True,mode='poziom' if self.mode.currentIndex() else 'most',
                         upper=self.upper.currentIndex(),clearance=self.clear.value(),ramp=self.ramp.value()))
        self.ed.dimension('crossings',rows)
