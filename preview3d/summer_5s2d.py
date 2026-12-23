"""Second, temporary A/B run using the editor summer preset."""
import tempfile
from pathlib import Path
import shutil
import terrain_lab_5s2d as lab
from compare_5s2d import compare

def summer(output):
    E = lab.E
    name = 'Oval_01'
    source = next(p for n,p,r in E.route.catalogue() if n==name)
    saved = E.environment.Settings(E.route.paths(source,name)[1]).value
    env = E.environment.apply_structured(saved,season='Lato',daytime='Dzień',
                                         weather_name='Słonecznie (Sunny)')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for variant in ('baseline','detail'):
            lab.build(name,root/variant,variant,env)
        compare(root)
        output.mkdir(parents=True,exist_ok=False)
        for f in root.iterdir():
            if f.is_file():
                shutil.copyfile(f,output/f.name)

if __name__=='__main__':
    summer(lab.E.scene.ROOT/'BSR_Diagnostics'/'5S2D'/'Summer')
