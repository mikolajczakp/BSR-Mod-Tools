"""Private, checked .bsrmap build. Never register the temporary source in the editor."""
import json
from pathlib import Path
import tempfile
import bsrmap
import terrain_d1 as d1


def build(package, target, label, key, conditions=None):
    if not __debug__:
        raise RuntimeError('Włącz kontrole Pythona (bez -O).')
    name = package[0]['project']
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        path,radius,_ = bsrmap.import_map(package,name,private_root=Path(tmp))
        source = path,radius
        env = bsrmap.environment.Settings(bsrmap.route.paths(path,name)[1]).value
        if conditions:
            import race_weather
            env = race_weather.settings(env,conditions)
        terrain = d1.Compact(env.is_winter)
        terrain.seasonal = True
        terrain.conditions = conditions
        report = d1.E.build(name,target,env,terrain_pass=terrain,source=source)
        report.update(installed_as=label,map_cache=key)
        (target/'world.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
        d1.check_game_package.check(target,env,source=source)
        return report
