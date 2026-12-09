import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from jd_agent.providers import ProviderError, read_job_url


class JobUrlTests(unittest.TestCase):
    job_id = "b0427723-490e-47c1-8312-bdefd43c93aa"
    url = f"https://example.zhiye.com/campus/detail?source=portal&jobAdId={job_id}"

    def test_zhiye_reads_structured_job_instead_of_page_shell(self):
        entry = {"Id": self.job_id, "JobAdName": "示例岗位", "Duty": "<p>编写程序</p><p>维护系统</p>",
                 "Require": "熟悉 API\n能够解释设计", "LocNames": ["上海市"]}
        payload = json.dumps({"Code": 200, "Data": entry})
        with patch("jd_agent.providers.fetch_job_document", side_effect=[
            ("text/html", "<title>示例企业</title><script>PortalShell</script>"), ("application/json", payload),
        ]) as fetch:
            job = read_job_url(self.url)
        endpoint = urlsplit(fetch.call_args.args[0])
        self.assertEqual(endpoint.netloc, "example.zhiye.com")
        self.assertEqual(endpoint.path, "/api/JobAd/GetJobAdInfo")
        self.assertEqual(parse_qs(endpoint.query)["jobAdId"], [self.job_id])
        self.assertEqual(job, "示例企业\n示例岗位\n上海市\n工作职责\n编写程序\n维护系统\n任职资格\n熟悉 API\n能够解释设计")

    def test_zhiye_rejects_another_job_and_regular_page_keeps_static_extraction(self):
        wrong = json.dumps({"Code": 200, "Data": {"Id": "different", "JobAdName": "其他岗位", "Duty": "正文"}})
        with patch("jd_agent.providers.fetch_job_document", side_effect=[("text/html", ""), ("application/json", wrong)]):
            with self.assertRaisesRegex(ProviderError, "未能获取该北森岗位"):
                read_job_url(self.url)
        paragraph = "This is a public job posting with a detailed role description and qualification list."
        with patch("jd_agent.providers.fetch_job_document", return_value=("text/html", f"<p>{paragraph}</p>")) as fetch:
            self.assertEqual(read_job_url("https://example.org/campus/detail?jobAdId=demo"), paragraph)
        fetch.assert_called_once()
