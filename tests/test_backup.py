import os
import json
import hashlib
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from io import BytesIO
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BackupRestoreTest(unittest.TestCase):
    def test_backup_and_restore_preserve_database(self):
        with tempfile.TemporaryDirectory(prefix="hs-backup-test-") as temp:
            data=Path(temp)/"data"; backup=Path(temp)/"backups"; restored=Path(temp)/"restored"
            documents=data/"documents"; documents.mkdir(parents=True)
            photos=data/"photos"; photos.mkdir(parents=True)
            content=b"opaque private image test bytes"
            storage_key="a"*32+".png"
            (documents/storage_key).write_bytes(content)
            photo_content=b"local family photo bytes"
            photo_key="c"*32+".png"
            thumb_content=b"local photo thumbnail bytes"
            thumb_key="d"*32+".jpg"
            (photos/photo_key).write_bytes(photo_content)
            (photos/thumb_key).write_bytes(thumb_content)
            video_header=b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41"
            video_content=video_header + bytes(10 * 1024 * 1024 + 1 - len(video_header))
            self.assertGreater(len(video_content), 10 * 1024 * 1024)
            video_key="e"*32+".mp4"
            video_thumb=b"local video thumbnail bytes"
            video_thumb_key="f"*32+".jpg"
            (photos/video_key).write_bytes(video_content)
            (photos/video_thumb_key).write_bytes(video_thumb)
            env=dict(os.environ,DATA_DIR=str(data),BACKUP_DIR=str(backup),DOCUMENTS_DIR=str(documents),PHOTOS_DIR=str(photos),
                     HOUSEHOLD_TIMEZONE="America/Chicago",AI_ENABLED="false",MCP_ENABLED="true",
                     MCP_HTTP_ENABLED="true",MCP_HTTP_ALLOWED_HOSTS="householdsix.home.arpa:8443",
                     MCP_HTTP_ALLOWED_ORIGINS="https://householdsix.home.arpa:8443",
                     MCP_HTTP_REQUESTS_PER_MINUTE="120",CALENDAR_ICS_SUBSCRIPTIONS_ENABLED="true",
                     CALENDAR_CALDAV_ENABLED="true",CALDAV_CREDENTIALS_KEY="61"*32,
                     CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED="false",
                     CALENDAR_GOOGLE_ENABLED="true",CALENDAR_MICROSOFT_ENABLED="false",
                     GOOGLE_CALENDAR_CLIENT_ID="public-client-id",
                     GOOGLE_CALENDAR_CLIENT_SECRET="do-not-back-up-google-secret",
                     MICROSOFT_CALENDAR_CLIENT_SECRET="do-not-back-up-microsoft-secret",
                     CALENDAR_PROVIDER_CREDENTIALS_KEY="62"*32,
                     HOUSEHOLD_SECRET_FOR_TEST="do-not-back-up")
            command = (
                "from app.server import migrate,connect;migrate();c=connect();"
                "c.execute(\"INSERT INTO households(id,name) VALUES('home','Home')\");"
                "c.execute(\"INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('owner','home','owner','hash','Owner','owner')\");"
                "from app.calendar_providers import encrypt_provider_tokens;"
                "provider_token_cipher=encrypt_provider_tokens('google-account','home','google',"
                "{'access_token':'private-provider-access','refresh_token':'private-provider-refresh',"
                "'expires_at':'2026-12-04T00:00:00Z','token_type':'Bearer'});"
                "c.execute(\"INSERT INTO calendar_provider_accounts(id,household_id,provider,display_name,token_ciphertext,expires_at,created_by) VALUES(?,?,?,?,?,?,?)\","
                "('google-account','home','google','Google Calendar',provider_token_cipher,'2026-12-04T00:00:00Z','owner'));"
                "c.execute(\"INSERT INTO calendar_subscriptions(id,household_id,calendar_id,name,source_url,source_type,credentials_ciphertext,next_sync_at,created_by) VALUES('caldav-source','home','home:family','Family CalDAV','https://calendar.example/dav/family/','caldav',X'00112233445566778899aabbccddeeff','2026-12-04T12:00:00Z','owner')\");"
                f"c.execute(\"INSERT INTO documents(id,household_id,title,category,access_scope,original_name,storage_key,content_type,size_bytes,sha256,created_by) VALUES('doc','home','Proof','other','adults','proof.png',{storage_key!r},'image/png',{len(content)},{hashlib.sha256(content).hexdigest()!r},'owner')\");"
                f"c.execute(\"INSERT INTO photos(id,household_id,album,caption,access_scope,display_allowed,original_name,storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,thumbnail_sha256,created_by) VALUES('photo','home','Family','Trip','household',1,'photo.png',{photo_key!r},{thumb_key!r},'image/png',{len(photo_content)},{hashlib.sha256(photo_content).hexdigest()!r},{len(thumb_content)},{hashlib.sha256(thumb_content).hexdigest()!r},'owner')\");"
                f"c.execute(\"INSERT INTO photos(id,household_id,album,caption,access_scope,display_allowed,original_name,storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,thumbnail_sha256,created_by) VALUES('clip','home','Family','Birthday','household',1,'clip.mp4',{video_key!r},{video_thumb_key!r},'video/mp4',{len(video_content)},{hashlib.sha256(video_content).hexdigest()!r},{len(video_thumb)},{hashlib.sha256(video_thumb).hexdigest()!r},'owner')\");"
                "c.commit();c.close()"
            )
            subprocess.run([sys.executable,"-c",command],cwd=ROOT,env=env,check=True)
            subprocess.run([sys.executable,"scripts/backup.py"],cwd=ROOT,env=env,check=True,capture_output=True,text=True)
            archive=next(backup.glob("*.tar.gz"))
            restore_env=dict(os.environ,DATA_DIR=str(restored),DOCUMENTS_DIR=str(restored/"documents"),PHOTOS_DIR=str(restored/"photos"))
            subprocess.run([sys.executable,"scripts/restore.py",str(archive)],cwd=ROOT,env=restore_env,check=True,capture_output=True,text=True)
            with sqlite3.connect(restored/"household.sqlite3") as con:
                self.assertEqual(con.execute("SELECT name FROM households WHERE id='home'").fetchone()[0],"Home")
                self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                self.assertEqual(con.execute("SELECT title FROM documents WHERE id='doc'").fetchone()[0], "Proof")
                self.assertEqual(con.execute("SELECT album FROM photos WHERE id='photo'").fetchone()[0], "Family")
                self.assertEqual(con.execute("SELECT content_type FROM photos WHERE id='clip'").fetchone()[0], "video/mp4")
                self.assertEqual(con.execute("SELECT source_type,credentials_ciphertext FROM calendar_subscriptions WHERE id='caldav-source'").fetchone(),
                                 ("caldav", bytes.fromhex("00112233445566778899aabbccddeeff")))
                provider_account = con.execute("SELECT provider,token_ciphertext FROM calendar_provider_accounts WHERE id='google-account'").fetchone()
                self.assertEqual(provider_account[0], "google")
                self.assertNotIn(b"private-provider-access", provider_account[1])
            self.assertEqual((restored/"documents"/storage_key).read_bytes(), content)
            self.assertEqual((restored/"photos"/photo_key).read_bytes(), photo_content)
            self.assertEqual((restored/"photos"/thumb_key).read_bytes(), thumb_content)
            self.assertEqual((restored/"photos"/video_key).read_bytes(), video_content)
            self.assertEqual((restored/"photos"/video_thumb_key).read_bytes(), video_thumb)
            config=json.loads((restored/"configuration.json").read_text())
            self.assertEqual(config["environment"]["HOUSEHOLD_TIMEZONE"], "America/Chicago")
            self.assertEqual(config["environment"]["MCP_HTTP_ENABLED"], "true")
            self.assertEqual(config["environment"]["MCP_HTTP_ALLOWED_HOSTS"], "householdsix.home.arpa:8443")
            self.assertEqual(config["environment"]["MCP_HTTP_ALLOWED_ORIGINS"], "https://householdsix.home.arpa:8443")
            self.assertEqual(config["environment"]["MCP_HTTP_REQUESTS_PER_MINUTE"], "120")
            self.assertEqual(config["environment"]["CALENDAR_ICS_SUBSCRIPTIONS_ENABLED"], "true")
            self.assertEqual(config["environment"]["CALENDAR_CALDAV_ENABLED"], "true")
            self.assertEqual(config["environment"]["CALENDAR_CALDAV_BIDIRECTIONAL_ENABLED"], "false")
            self.assertEqual(config["environment"]["CALENDAR_GOOGLE_ENABLED"], "true")
            self.assertEqual(config["environment"]["CALENDAR_MICROSOFT_ENABLED"], "false")
            self.assertEqual(config["environment"]["GOOGLE_CALENDAR_CLIENT_ID"], "public-client-id")
            self.assertNotIn("GOOGLE_CALENDAR_CLIENT_SECRET", config["environment"])
            self.assertNotIn("MICROSOFT_CALENDAR_CLIENT_SECRET", config["environment"])
            self.assertNotIn("CALENDAR_PROVIDER_CREDENTIALS_KEY", config["environment"])
            self.assertNotIn("CALDAV_CREDENTIALS_KEY", config["environment"])
            self.assertNotIn("HOUSEHOLD_SECRET_FOR_TEST", config["environment"])
            with sqlite3.connect(data/"household.sqlite3") as con:
                original_provider_cipher = con.execute(
                    "SELECT token_ciphertext FROM calendar_provider_accounts WHERE id='google-account'").fetchone()[0]
            self.assertEqual(provider_account[1], original_provider_cipher)
            with tarfile.open(archive, "r:gz") as saved_archive:
                snapshot_db = saved_archive.extractfile("household.sqlite3").read()
            self.assertNotIn(b"private-provider-access", snapshot_db)
            self.assertNotIn(b"private-provider-refresh", snapshot_db)
            self.assertNotEqual((restored/"documents"/storage_key).stat().st_mode & 0o777, 0o644)
            self.assertNotEqual((restored/"photos"/photo_key).stat().st_mode & 0o777, 0o644)

    def test_backup_rejects_files_that_do_not_match_document_metadata(self):
        with tempfile.TemporaryDirectory(prefix="hs-backup-mismatch-") as temp:
            data=Path(temp)/"data"; backup=Path(temp)/"backups"; documents=data/"documents"
            documents.mkdir(parents=True)
            photos=data/"photos"; photos.mkdir(parents=True)
            content=b"metadata says this was the original"
            storage_key="b"*32+".png"
            (documents/storage_key).write_bytes(b"changed after the record was written")
            photo_key="e"*32+".png"; thumbnail_key="f"*32+".jpg"; photo=b"expected photo bytes"; thumbnail=b"expected thumb bytes"
            (photos/photo_key).write_bytes(b"changed family photo")
            (photos/thumbnail_key).write_bytes(thumbnail)
            env=dict(os.environ,DATA_DIR=str(data),BACKUP_DIR=str(backup),DOCUMENTS_DIR=str(documents),PHOTOS_DIR=str(photos))
            command = (
                "from app.server import migrate,connect;migrate();c=connect();"
                "c.execute(\"INSERT INTO households(id,name) VALUES('home','Home')\");"
                "c.execute(\"INSERT INTO users(id,household_id,username,password_hash,display_name,role) VALUES('owner','home','owner','hash','Owner','owner')\");"
                f"c.execute(\"INSERT INTO documents(id,household_id,title,category,access_scope,original_name,storage_key,content_type,size_bytes,sha256,created_by) VALUES('doc','home','Proof','other','adults','proof.png',{storage_key!r},'image/png',{len(content)},{hashlib.sha256(content).hexdigest()!r},'owner')\");"
                f"c.execute(\"INSERT INTO photos(id,household_id,album,caption,access_scope,original_name,storage_key,thumbnail_key,content_type,size_bytes,sha256,thumbnail_size_bytes,thumbnail_sha256,created_by) VALUES('photo','home','Family','Trip','household','photo.png',{photo_key!r},{thumbnail_key!r},'image/png',{len(photo)},{hashlib.sha256(photo).hexdigest()!r},{len(thumbnail)},{hashlib.sha256(thumbnail).hexdigest()!r},'owner')\");"
                "c.commit();c.close()"
            )
            subprocess.run([sys.executable,"-c",command],cwd=ROOT,env=env,check=True)
            result=subprocess.run([sys.executable,"scripts/backup.py"],cwd=ROOT,env=env,capture_output=True,text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(backup.iterdir()), [])

    def test_restore_rejects_archive_path_traversal(self):
        with tempfile.TemporaryDirectory(prefix="hs-backup-path-test-") as temp:
            root=Path(temp); archive=root/"unsafe.tar.gz"; data=root/"restored"
            with tarfile.open(archive,"w:gz") as tar:
                info=tarfile.TarInfo("documents/../../outside.txt")
                payload=b"not a document"
                info.size=len(payload)
                tar.addfile(info,BytesIO(payload))
            result=subprocess.run([sys.executable,"scripts/restore.py",str(archive)],cwd=ROOT,
                env=dict(os.environ,DATA_DIR=str(data)),capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(data.exists())

    def test_restore_refuses_document_storage_symlink_destination(self):
        with tempfile.TemporaryDirectory(prefix="hs-restore-symlink-") as temp:
            root=Path(temp); archive=root/"valid.tar.gz"; data=root/"restored"; outside=root/"outside"
            outside.mkdir()
            db=root/"household.sqlite3"
            with sqlite3.connect(db):
                pass
            with tarfile.open(archive,"w:gz") as tar:
                tar.add(db,arcname="household.sqlite3")
            data.mkdir()
            for directory in ("documents", "photos"):
                with self.subTest(directory=directory):
                    (data/directory).symlink_to(outside, target_is_directory=True)
                    result=subprocess.run([sys.executable,"scripts/restore.py",str(archive)],cwd=ROOT,
                        env=dict(os.environ,DATA_DIR=str(data)),capture_output=True,text=True)
                    self.assertNotEqual(result.returncode,0)
                    self.assertFalse((data/"household.sqlite3").exists())
                    (data/directory).unlink()
            self.assertEqual(list(outside.iterdir()), [])

    def test_restore_refuses_broken_database_and_configuration_symlinks(self):
        with tempfile.TemporaryDirectory(prefix="hs-restore-broken-link-") as temp:
            root=Path(temp); archive=root/"valid.tar.gz"; outside=root/"outside"
            outside.mkdir()
            db=root/"household.sqlite3"
            with sqlite3.connect(db):
                pass
            configuration=root/"configuration.json"
            configuration.write_text(json.dumps({"format": 1, "environment": {"APP_URL": "https://example.test"}}))
            with tarfile.open(archive,"w:gz") as tar:
                tar.add(db,arcname="household.sqlite3")
                tar.add(configuration,arcname="configuration.json")
            for target_name in ("household.sqlite3", "configuration.json"):
                with self.subTest(target=target_name):
                    data=root/target_name.replace(".", "-")
                    data.mkdir()
                    (data/target_name).symlink_to(outside/f"{target_name}-missing")
                    result=subprocess.run([sys.executable,"scripts/restore.py",str(archive)],cwd=ROOT,
                        env=dict(os.environ,DATA_DIR=str(data)),capture_output=True,text=True)
                    self.assertNotEqual(result.returncode,0)
                    self.assertFalse((outside/f"{target_name}-missing").exists())
                    self.assertFalse((data/"household.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
