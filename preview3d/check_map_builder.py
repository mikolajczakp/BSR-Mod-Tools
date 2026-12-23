"""Build the five archived maps independently from saved projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import json
import map_builder as builder

if __name__=='__main__':
    root = builder.bsrmap.scene.ROOT
    results = {}
    files = sorted((root/'BSR_AI_WORKSPACE/WORLD_PROJECTS/BSRMAP_5S2C').glob('*.bsrmap'))
    assert len(files)==5
    for f in files:
        start = perf_counter()
        with TemporaryDirectory() as tmp:
            report = builder.build(builder.bsrmap.read_map(f),Path(tmp)/'track','ZZMap_Test','test')
            a = report['assets']
            assert report['visuals']['experimental_terrain']['version']=='5S.2D.1'
            results[f.stem] = dict(seconds=round(perf_counter()-start,2),files=len(a['files']),
                                    unique=a['unique'],logical=a['logical'])
            print(f.stem,results[f.stem],flush=True)
    (root/'BSR_Diagnostics/5S2E').mkdir(exist_ok=True)
    (root/'BSR_Diagnostics/5S2E/builds.json').write_text(json.dumps(results,indent=2),'utf8')
