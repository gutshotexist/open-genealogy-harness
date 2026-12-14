import unittest
from unittest.mock import patch

from locate_genodb_mirror_multi import (
    Candidate,
    find_belarus_candidates,
    find_candidates,
    mirror_url,
    normalize_dgs,
    normalize_frame,
    parse_jpeg_comment,
    probe_candidate,
)


class MultiMirrorLocatorTests(unittest.TestCase):
    def test_chernigov_selftest_candidate_and_comment(self):
        tree = {
            "Украина, Черниговский архив/Ф. 0100/Ф. 0100, о. 0001/Ф. 0100, о. 0001, д. 0042/": {
                "files": ["0012.jpg"]
            }
        }
        candidates = find_candidates(tree, fond=100, opis=1, delo=42, index="chernigov")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(parse_jpeg_comment(b"\xff\xd8 film 70001234, frame 00012"), ("70001234", "00012"))
        self.assertTrue(mirror_url(candidates[0].path, "0012.jpg", "chernigov").startswith("https://geno-dbase.ru/storage/Russian_Empire_2/Chernigov/"))

    def test_belarus_range_leaf_is_located(self):
        tree = {
            "Minsk/Ф. 1781/Ф. 1781, о. 0036/Ф. 1781, о. 0036, д. 0002 - Ф. 1781, о. 0036, д. 0134/1920785/": {
                "files": ["0001.jpg", "0764.jpg"]
            }
        }
        candidates = find_belarus_candidates(tree, fond=1781, opis=36, delo=100)
        self.assertEqual(len(candidates), 1)
        url = mirror_url(candidates[0].path, "0001.jpg", "belarus")
        self.assertTrue(url.startswith("https://geno-dbase.ru/storage/Russian_Empire_2/Belarus/"))
        self.assertIn("Minsk/%D0%A4.%201781", url)

    def test_normalization_and_comment(self):
        self.assertEqual(normalize_frame("540"), "0540")
        self.assertEqual(normalize_dgs("007001234"), "7001234")
        self.assertEqual(parse_jpeg_comment(b"film 7001234, frame 00540"), ("7001234", "00540"))

    @patch("locate_genodb_mirror_multi.read_prefix", return_value=(b"\xff\xd8\xff\xe0 film 7001234, frame 0001", "image/jpeg"))
    def test_probe_validates_jpeg_and_comment(self, _read):
        c = Candidate("Minsk/Ф. 1781/Ф. 1781, о. 0036/1920785/", 1, "0001.jpg", "0001.jpg")
        p = probe_candidate(c, frame="1", expected_dgs="007001234", index="belarus")
        self.assertTrue(p.available)
        self.assertTrue(p.jpeg_magic)
        self.assertTrue(p.dgs_matches)
        self.assertTrue(p.frame_matches)


if __name__ == "__main__":
    unittest.main()
