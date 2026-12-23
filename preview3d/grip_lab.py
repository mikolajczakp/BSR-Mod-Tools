"""Create once, preserving any later edits to the test circuit."""
from dataclasses import replace
import scene
import route
import road_profile
import environment
import sculpt

NAME = 'Grip_5Q'


def dirt_strip(name):
    """Matched soil patches beside the centre of the asphalt straight."""
    path,radius = next((p,r) for n,p,r in route.catalogue() if n==name)
    terrain = route.paths(path,name)[2]
    if name not in (NAME,'Grip_100') or terrain.exists():
        raise FileExistsError(terrain)
    doc = sculpt.Terrain(scene.load(path,2,radius),terrain)
    for y in (-41.5,-34.5):
        for x in range(-12,13):
            doc.dab((x,y),'both_earth',2.2,1.)
    doc.finish()
    doc.save()


def create(control=False):
    name = 'Grip_100' if control else NAME
    layout = scene.v1.Layout(name,[(-38,-38),(38,-38),(38,38),(-38,38)],width=5.,mountains=0)
    draft = route.Draft(road_profile.adapt(layout,{}),10.,True).update(
        surfaces=('asphalt','gravel','grass','sand'),fence_style='rail',fence_height=.6)
    project = route.Project(None,name,10.)
    path = project.save(name,draft)
    env = environment.Settings(route.paths(path,name)[1])
    profile = environment.GRIP_PRESETS['Neutralnie' if control else 'Sucho']
    env.value = replace(env.value,physics=True,**dict(zip(environment.GRIP,profile)))
    env.save()
    dirt_strip(name)
    return path


if __name__=='__main__':
    print(create())
    print(create(True))
