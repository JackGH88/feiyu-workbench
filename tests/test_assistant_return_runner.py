import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

source=Path(__file__).resolve().parents[1]/'resources/writing-workbench-return/scripts/return_to_workbench.py'
spec=importlib.util.spec_from_file_location('return_runner',source)
runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)

class ReturnRunnerTest(unittest.TestCase):
    def test_content_over_limit_is_rejected_not_truncated(self):
        with self.assertRaises(runner.ReturnError):
            runner.build_package({'id':'task','token':'secret','endpoint':'http://127.0.0.1:18427/api/writing-agent-tasks/task'}, {'content':'中'*100001})

    def test_retry_validates_endpoint_before_network(self):
        with patch.object(runner.urllib.request,'build_opener') as opener:
            with self.assertRaises(runner.ReturnError):
                runner.post_package({'endpoint':'https://example.com/api/writing-agent-tasks/x','token':'secret','body':{'content':'test'}})
            opener.assert_not_called()

    def test_untrusted_submission_id_cannot_escape_outbox(self):
        with tempfile.TemporaryDirectory() as directory:
            descriptor=Path(directory)/'task.json'
            path=runner.outbox_path(descriptor,{'taskId':'../x','body':{'submissionId':'../../outside'}})
            self.assertEqual(path.parent,Path(directory)/'return-outbox')
