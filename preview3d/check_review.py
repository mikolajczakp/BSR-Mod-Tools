"""Private check of the export pipeline, no game writes or visible dialogs."""
from pathlib import Path
import tempfile,sys
from contextlib import closing
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
import track_check as C
import library_export as X
from review_dialog import Review
from check_bsrmap import reject
M,L = C.M,X.L
sys.path.insert(0,str(L.ROOT/'BSR_Diagnostics/5T3'))
import store


def report(src,ok=True):
    dialog=Review(None,src)
    assert dialog.job.waitForFinished(60000)
    assert dialog.go.isEnabled()==ok and not dialog.isVisible(),dialog.report.toPlainText()
    return dialog.result_data


def run(root):
    name='Oval_01'
    src=M.route.destination(name)
    details=M.metadata(name)
    maps=root/'CustomTracks'
    plan=X.destination(maps,name)
    assert not plan[1]
    result=report(src)
    assert result['warnings'] and result['gates']==11
    X.install(src,details,maps,plan,result['snapshot'])
    archive=plan[0]
    old=archive.read_bytes()
    first=L.inspect_map(archive)
    plan=X.destination(maps,name)
    assert plan[1]==first.archive
    with patch.object(M.route,'ROOT',root/'private'):
        src,_,_=M.import_map(M.read_map(archive),name)
        layout=M.decode(src.read_bytes())
        layout['gates']=17
        src.write_bytes(M.encode(layout))
        assert not report(src,False)
        layout['gates']=12
        src.write_bytes(M.encode(layout))
        result2=report(src)
        assert result2['gates']==12
        reject(lambda:X.install(src,details,maps,plan,result['snapshot']))
        with patch.object(L,'catalog',return_value=([],[])):
            reject(lambda:X.install(src,details,maps,plan,result2['snapshot']))
        assert archive.read_bytes()==old
        X.install(src,details,maps,plan,result2['snapshot'])
        catalog,issues=L.catalog(maps)
        assert len(catalog)==1 and not issues
        second=catalog[0]
        reject(lambda:X.install(src,details,maps,plan,result2['snapshot']))
        duplicate=maps/'Library'/archive.name
        duplicate.parent.mkdir()
        duplicate.write_bytes(old)
        reject(lambda:X.destination(maps,name))
    k1,k2=[store.identity(e,'test') for e in (first,second)]
    assert k1!=k2
    with closing(store.Store(root/'test.sqlite',1024**2)) as db:
        for i,(key,data) in enumerate(((k1,old),(k2,archive.read_bytes()))):
            assert not db.restore(key,root/'miss')
            folder=root/str(i)
            (maps/'sample.bin').write_bytes(data)
            db.put(key,maps,dict(map_cache=key,assets=dict(version=1,files={'sample.bin':store.sha(data)})))
            assert db.restore(key,folder) and (folder/'sample.bin').read_bytes()==data
    print('9A.5 OK · validation, update, conflict, rollback, SQLite miss and hit')


if __name__=='__main__':
    app=QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
