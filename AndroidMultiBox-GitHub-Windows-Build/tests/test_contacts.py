import importlib.util, tempfile
from pathlib import Path
spec=importlib.util.spec_from_file_location('multibox', Path(__file__).parents[1]/'app.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

def test_vcard_parse_and_dedupe():
    src='BEGIN:VCARD\nVERSION:3.0\nFN:Alice\nTEL;TYPE=CELL:+84 912-345-678\nEND:VCARD\nBEGIN:VCARD\nVERSION:3.0\nFN:Alice2\nTEL:+84912345678\nEND:VCARD\n'
    people=m.parse_vcard(src)
    assert len(people)==1 and people[0]['name']=='Alice'

def test_csv_import():
    with tempfile.NamedTemporaryFile('w',suffix='.csv',encoding='utf-8',delete=False,newline='') as f:
        f.write('姓名,手机号\n小明,+8613800000000\n小红,13800000000\n'); path=f.name
    try:
        people=m.load_contacts(path)
        assert len(people)==2 and people[0]['name']=='小明'
    finally: Path(path).unlink(missing_ok=True)

def test_vcard_export():
    text=m.make_vcard([{'name':'小明','phone':'+8613800000000'}])
    assert text.count('BEGIN:VCARD')==1 and 'TEL;TYPE=CELL:+8613800000000' in text
