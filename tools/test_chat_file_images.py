"""Regression: valid images sent as QQ file attachments must reach the media list."""
from pathlib import Path
import hashlib,importlib.util,io,json,sys,tempfile,unittest
from PIL import Image
HELPER=Path("E:/XUNTIAN/workspace/tools/prepare_chat_read.py")
spec=importlib.util.spec_from_file_location("file_image_reader_review",HELPER)
tool=importlib.util.module_from_spec(spec);sys.modules[spec.name]=tool;spec.loader.exec_module(tool)
class FileImageTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix="qq-file-image-");self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name);self.media=self.root/"resources";self.media.mkdir()
  self.source=self.root/"source.json";self.out=self.root/"batch.json"
 def image_file(self,name,fmt="PNG"):
  path=self.media/name;path.parent.mkdir(parents=True,exist_ok=True)
  Image.new("RGB",(12,7),"red").save(path,format=fmt);return path
 def ref(self,path,kind="file"):
  return dict(type=kind,filename=path.name,localPath=path.relative_to(self.media).as_posix())
 def prepare(self,refs):
  data=dict(messages=[dict(id="one",seq="1",time="2026-09-18T06:03:56Z",sender=dict(name="fixture"),system=False,
   content=dict(text="fixture",elements=[],resources=refs))])
  self.source.write_text(json.dumps(data),encoding="utf-8")
  original=self.source.read_bytes()
  tool.prepare_read_batch(self.source,None,self.media,self.out,1)
  self.assertEqual(self.source.read_bytes(),original)
  return json.loads(self.out.read_bytes())["payload"]
 def test_valid_jpeg_file_attachment_is_media_without_claiming_view(self):
  p=self.image_file("files/photo.jpg","JPEG");v=self.prepare([self.ref(p)])
  self.assertEqual(len(v["media"]),1);m=v["media"][0]
  self.assertEqual((m["reference"]["type"],m["format"],m["size"]),("file","JPEG",[12,7]))
  self.assertEqual(m["sha256"],hashlib.sha256(p.read_bytes()).hexdigest())
  self.assertFalse(m["actuallyViewed"]);self.assertTrue(v["preparedNotActuallyReadYet"])
  self.assertEqual(v["otherResources"],[]);self.assertFalse(v["producerCursorTouched"])
 def test_file_gif_remains_animation_and_deduplicates_same_native_image(self):
  p=self.media/"animated.GIF";a=Image.new("RGB",(4,4),"red");z=Image.new("RGB",(4,4),"blue")
  a.save(p,format="GIF",save_all=True,append_images=[z],duration=60,loop=0)
  before=p.read_bytes();v=self.prepare([self.ref(p),self.ref(p,"image")])
  self.assertEqual(len(v["media"]),2);self.assertEqual(v["media"][0]["frames"],2)
  self.assertTrue(v["media"][0]["actualNewViewNeeded"])
  self.assertFalse(v["media"][1]["actualNewViewNeeded"]);self.assertEqual(v["media"][1]["sameBatchFirstMediaIndex"],0)
  preview=self.root/"preview.png";r=tool.preview_first_frame(self.out,0,preview)
  self.assertFalse(r["actuallyViewed"]);self.assertTrue(r["learningCoverageNotChanged"])
  self.assertEqual(p.read_bytes(),before);self.assertTrue(all(not m["actuallyViewed"] for m in v["media"]))
 def test_nonimage_and_disguised_image_attachment_stay_explicit_other_resources(self):
  plain=self.media/"note.txt";plain.write_bytes(b"plain text")
  fake=self.media/"fake.jpg";fake.write_bytes(b"not image bytes")
  v=self.prepare([self.ref(plain),self.ref(fake)])
  self.assertEqual(v["media"],[])
  self.assertEqual([x["status"] for x in v["otherResources"]],["NON_IMAGE_OR_NO_PATH","IMAGE_METADATA_UNREADABLE"])
 def test_file_image_cannot_escape_explicit_media_root(self):
  p=self.root/"outside.jpg";Image.new("RGB",(2,2),"red").save(p)
  with self.assertRaisesRegex(ValueError,"MEDIA_PATH_ESCAPES_ROOT"):
   self.prepare([dict(type="file",filename="outside.jpg",localPath="../outside.jpg")])
  self.assertFalse(self.out.exists())
 def test_existing_native_image_behavior_is_preserved(self):
  p=self.image_file("images/native.png");v=self.prepare([self.ref(p,"image")])
  self.assertEqual(len(v["media"]),1);self.assertEqual(v["media"][0]["format"],"PNG")
  self.assertFalse(v["media"][0]["actuallyViewed"]);self.assertEqual(v["otherResources"],[])
if __name__=="__main__":unittest.main(verbosity=2)

