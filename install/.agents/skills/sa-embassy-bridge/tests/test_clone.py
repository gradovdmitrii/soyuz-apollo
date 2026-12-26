"""
---
name: cloud-bridge-test-clone
description: Verify the Cloud-Clone contract in temporary fixtures.
type: script
inputs: unittest discovery
outputs: test results
side_effects: isolated temporary data only
destructive: false
requires_owner: false
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (SA-Cloud-Clone packaging) | 2026-12
---
"""
from datetime import datetime, timedelta, timezone
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path

CODE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0,str(CODE))
import sa_cloud_clone as cli
import parcel_engine as pe
import family_registry as fr

class Clone(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work=Path(self.temp.name)
        self.a=self.work/'a'
        self.staging=self.work/'staging'
        self.staging.mkdir()
        self.sphere="system-projects/s-a-forge"
        self.put(self.a,'sa.py',b'# test only\n')
        self.put(self.a,'.agents/sa/__init__.py',b'')
        self.put(self.a,'.agents/AGENTS.md',b'name: core-manual\norigin: Soyuz-Apollo Framework\n')
        self.put(self.a,'.agents/VERSION',b'0.6.1-rc.1 (src abc1234)\n')
        self.put(self.a,'AGENTS.md',('# Soyuz-Apollo installation\n'+''.join(f'- B{i}. Fixture\n' for i in range(2,10))).encode())
        self.put(self.a,self.sphere+'/AGENTS.md',b'# test scope\n')
        self.put(self.a,self.sphere+'/artifacts/test.pdf',b'%PDF fixture\x00\xff\n')
        self.put(self.a,'system-projects/nevalyashka/memory/'+self.sphere+'/chronicle/test.md',b'Fixture chronicle\n')
        self.put(self.a,'projects/other/AGENTS.md',b'# unrelated\n')
        self.put(self.a,'.agents/config/instance.toml',b'fixture-local-binding\n')
        self.put(self.a,'.agents/config/instance.example.toml',b'fixture-template\n')
        self.put(self.a,'.agents/update-backup/unportable.txt',b'unportable\n')
        self.put(self.a,self.sphere+'/.codex/config.toml',b'fixture-client-binding\n')
        self.zip=self.work/'fixture.zip'
        fr.init(self.a,'forge-2')
        for rev in range(3): fr.reserve(self.a,rev)

    @staticmethod
    def put(root,path,data):
        p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data);return p

    def call(self,*args,ok=True):
        p=subprocess.run([sys.executable,'-B',str(CODE/'sa_cloud_clone.py'),*map(str,args)],
                         capture_output=True,text=True,timeout=20)
        self.assertEqual(p.returncode,0 if ok else 1,p.stdout+p.stderr)
        return json.loads(p.stdout)

    def save(self,module=None,ok=True):
        return self.call('save','--station',self.a,'--module', module or self.sphere,
                         '--direction','cloud-to-cloud','--station-name','forge-2','--target-role','clone','--clone-number',2,'--out',self.zip,ok=ok)

    def receive(self,sha,module=None,ok=True):
        return self.call('receive','--module',module or self.sphere,'--direction','cloud-to-cloud',
                         '--bundle',self.zip,'--sha256',sha,'--staging',self.staging,'--expect-target-root','S-A-C-forge-2-2',ok=ok)

    def test_registry_travels_with_partial_parcel_and_act_is_linked(self):
        sent=self.save()
        with zipfile.ZipFile(self.zip) as z:
            names=z.namelist()
            self.assertIn("S-A-C-forge-2-2/.sa-clone/registry.json",names)
            self.assertFalse(any("issuer.local" in n for n in names))
        received=self.receive(sent["sha256"])
        path=Path(received["destination"])
        self.assertEqual((path/fr.REG).read_bytes(),(self.a/fr.REG).read_bytes())
        act=Path(received["acceptance_act"])
        self.assertEqual(act.name,"fixture.receipt.json")
        data=json.loads(act.read_text())
        self.assertEqual(data["parcel_id"],sent["parcel_id"])
        self.assertEqual(data["status"],"parcel_intact")
        self.assertFalse(data["live_station_updated"])

    def test_original_allocates_clone_cannot_and_stale_compare_only_reports(self):
        sent=self.save("station")
        q=Path(self.receive(sent["sha256"],module="station")["destination"])
        self.assertEqual(self.call('registry-reserve','--station',q,'--expected-revision',3,ok=False)["status"],
                         "clones_cannot_allocate_numbers")
        self.assertEqual(self.call('registry-reserve','--station',self.a,'--expected-revision',2,ok=False)["status"],
                         "registry_revision_changed")
        self.assertEqual(self.call('registry-reserve','--station',self.a,'--expected-revision',3)["number"],4)
        left=(q/fr.REG).read_bytes()
        cmp=self.call('registry-compare','--left',q/fr.REG,'--right',self.a/fr.REG)
        self.assertEqual(cmp["status"],"right_newer")
        self.assertEqual(cmp["missing_numbers"],[4])
        self.assertFalse(cmp["applied"])
        self.assertEqual((q/fr.REG).read_bytes(),left)

    def test_unreserved_clone_refused_without_archive(self):
        r=self.call('save','--station',self.a,'--station-name','forge-2','--module',self.sphere,
                    '--direction','cloud-to-cloud','--target-role','clone','--clone-number',4,'--out',self.zip,ok=False)
        self.assertEqual(r["status"],"clone_number_not_reserved")
        self.assertFalse(self.zip.exists())

    def test_exact_names(self):
        self.assertEqual(self.call('name','--kind','new','--name','forge-2')['name'],'S-A-forge-2')
        self.assertEqual(self.call('name','--kind','clone','--name','S-A-forge-2','--clone-number',2)['name'],'S-A-C-forge-2-2')
        self.assertEqual(self.call('name','--kind','clone','--name','S-A-forge-2','--clone-number',1)['name'],'S-A-C-forge-2-1')
        for n in ('',' name','Forge','unsafe/name','forge 2','Кузница'):
            self.call('name','--kind','new','--name',n,ok=False)

    def test_registry_name_used_in_legacy_folder_and_matches_named_root(self):
        args=('save','--station',self.a,'--module',self.sphere,'--direction','cloud-to-cloud','--target-role','clone','--clone-number',2,'--out',self.zip)
        self.assertEqual(self.call(*args,'--station-name','other',ok=False)['status'],'source_station_registry_mismatch')
        named=self.work/'S-A-forge-2'
        self.a.rename(named)
        args=('save','--station',named,*args[3:])
        self.assertEqual(self.call(*args,'--station-name','other',ok=False)['status'],'station_name_conflict')
        self.assertEqual(self.call(*args)['source_station'],'S-A-forge-2')

    def test_sphere_whole_with_external_chronicle_no_parallel_sphere(self):
        rec=self.save()
        self.assertTrue(self.zip.with_suffix('.receipt.json').is_file())
        self.assertEqual(hashlib.sha256(self.zip.read_bytes()).hexdigest(),rec['sha256'])
        result=self.receive(rec['sha256'])
        q=Path(result['destination'])
        self.assertEqual(q.name,'S-A-C-forge-2-2')
        self.assertEqual(json.loads((q.parent/'environment.json').read_text())['name'],'S-A-C-forge-2-2')
        self.assertEqual((q/self.sphere/'artifacts/test.pdf').read_bytes(),b'%PDF fixture\x00\xff\n')
        self.assertTrue((q/'system-projects/nevalyashka/memory'/self.sphere/'chronicle/test.md').is_file())
        self.assertFalse((q/self.sphere/'.codex').exists())
        self.assertFalse((q/'projects/other').exists())
        self.assertFalse(result['live_station_updated'])
        self.assertEqual(self.receive(rec['sha256'],ok=False)['status'],'environment_name_conflict')

    def test_zip_has_only_the_destination_root_with_relative_module(self):
        receipt=self.save()
        self.assertEqual(receipt["schema"], "sa-port-receipt/1")
        self.assertEqual(receipt["target_root"],"S-A-C-forge-2-2")
        with zipfile.ZipFile(self.zip) as z:
            self.assertEqual({n.split("/")[0] for n in z.namelist()}, {"S-A-C-forge-2-2"})
            self.assertIn("S-A-C-forge-2-2/.sa-clone-manifest.json",z.namelist())
            self.assertIn(f"S-A-C-forge-2-2/{self.sphere}/artifacts/test.pdf",z.namelist())
        q=Path(self.receive(receipt["sha256"])["destination"])
        self.assertFalse((q/q.name).exists())
        self.assertFalse((q/self.sphere/"s-a-forge").exists())

    def test_original_target_and_no_number_is_allocated(self):
        args=('save','--station',self.a,'--station-name','forge-2','--module',self.sphere,
              '--direction','cloud-to-local','--out',self.zip)
        self.assertEqual(self.call(*args,'--target-role','clone',ok=False)['status'],
                         'explicit_clone_number_required_or_invalid')
        rec=self.call(*args,'--target-role','original')
        with zipfile.ZipFile(self.zip) as z:
            self.assertEqual({n.split("/")[0] for n in z.namelist()},{"S-A-forge-2"})
        args=('receive','--module',self.sphere,'--direction','cloud-to-local','--bundle',self.zip,
              '--sha256',rec['sha256'],'--staging',self.staging)
        self.assertEqual(self.call(*args,'--expect-target-root','S-A-C-forge-2-1',ok=False)['status'],
                         'target_root_mismatch')
        self.assertEqual(Path(self.call(*args,'--expect-target-root','S-A-forge-2')['destination']).name,
                         'S-A-forge-2')

    def test_numbered_clone_keeps_family_when_saved_again(self):
        receipt=self.save("station")
        q=Path(self.receive(receipt["sha256"],module="station")["destination"])
        # A clone of number 2 can prepare a parcel for number 3 without nesting IDs or paths.
        rec=self.call('save','--station',q,'--direction','cloud-to-cloud','--module',self.sphere,
                      '--target-role','clone','--clone-number',3,'--out',self.work/'second.zip')
        self.assertEqual(rec['source_station'],'S-A-forge-2')
        self.assertEqual(rec['target_root'],'S-A-C-forge-2-3')

    def test_full_portable_station(self):
        rec=self.save('station')
        q=Path(self.receive(rec['sha256'],module='station')['destination'])
        self.assertTrue((q/'projects/other/AGENTS.md').exists())
        self.assertFalse((q/'.agents/config/instance.toml').exists())
        self.assertTrue((q/'.agents/config/instance.example.toml').exists())
        self.assertFalse((q/'.agents/update-backup').exists())
        self.assertEqual(self.call('inspect','--station',q)['status'],'station_recognized')

    def test_core_does_not_transport_projects(self):
        rec=self.save('core')
        q=Path(self.receive(rec['sha256'],module='core')['destination'])
        self.assertTrue((q/'sa.py').exists())
        self.assertFalse((q/'projects').exists())

    def test_refuse_wrong_hash_and_module_before_staging(self):
        rec=self.save()
        self.assertEqual(self.receive('0'*64,ok=False)['status'],'bundle_digest_mismatch')
        self.assertEqual(self.receive(rec['sha256'],module='station',ok=False)['status'],'module_mismatch')
        self.assertEqual(list(self.staging.iterdir()),[])

    def test_pack_refuses_changed_bytes_and_leaves_no_archive(self):
        m=cli.source(self.a,[self.sphere],'cloud-to-cloud')
        m['target_root']='S-A-C-forge-2-2'
        self.put(self.a,self.sphere+'/artifacts/test.pdf',b'Changed')
        with self.assertRaises(pe.Refusal):
            pe.pack(self.a,m,self.zip)
        self.assertFalse(self.zip.exists())

    def test_pack_refuses_new_file_after_inventory(self):
        m=cli.source(self.a,[self.sphere],'cloud-to-cloud')
        m['target_root']='S-A-C-forge-2-2'
        self.put(self.a,self.sphere+'/new.md',b'New file')
        with self.assertRaisesRegex(pe.Refusal,'source_changed'):
            pe.pack(self.a,m,self.zip)
        self.assertFalse(self.zip.exists())

    def test_create_only_receipt_and_off_station_output(self):
        saved=self.save()
        self.save(ok=False)
        self.assertEqual(hashlib.sha256(self.zip.read_bytes()).hexdigest(),saved['sha256'])
        r=self.call('save','--station',self.a,'--module',self.sphere,'--direction','cloud-to-cloud',
                    '--target-role','original','--out',self.a/'bad.zip',ok=False)
        self.assertEqual(r['status'],'output_must_be_outside_source_station')

    def test_named_module_not_arbitrary_path(self):
        self.assertEqual(self.save(self.sphere+'/artifacts',ok=False)['status'],'unknown_module')

    def test_local_inventory_diff_and_staleness(self):
        b=self.work/'b';shutil.copytree(self.a,b)
        self.put(b,self.sphere+'/added.md',b'New')
        self.put(b,self.sphere+'/artifacts/test.pdf',b'Other content')
        ins=[]
        for i,root in enumerate((self.a,b)):
            p=self.work/f'{i}.json'
            self.call('inventory','--station',root,'--module',self.sphere,'--station-id',f'host{i}','--check-id','fresh1','--out',p)
            ins.append(p)
        res=self.call('compare','--left',ins[0],'--right',ins[1],'--check-id','fresh1')
        self.assertIn(self.sphere+'/added.md',res['only_right'])
        self.assertIn(self.sphere+'/artifacts/test.pdf',res['different'])
        x=json.loads(ins[0].read_text())
        x['started_at']=x['checked_at']=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        ins[0].write_text(json.dumps(x))
        self.assertEqual(self.call('compare','--left',ins[0],'--right',ins[1],'--check-id','fresh1',ok=False)['status'],
                         'same_fresh_check_required')

    def test_absence_of_chronicle_is_explicit(self):
        shutil.rmtree(self.a/'system-projects/nevalyashka')
        self.assertEqual(self.save()['chronicle_not_found'],[self.sphere])

    def test_refuse_secret_named_file(self):
        self.put(self.a,self.sphere+'/.env',b'not transferred')
        self.assertEqual(self.save(ok=False)['status'],'potential_secret_path')
        self.assertFalse(self.zip.exists())

if __name__ == '__main__':
    unittest.main()
