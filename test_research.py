import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

db = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(db.name) / "test.db")
os.environ["GROQ_API_KEY"] = "offline-test"
import api, auth, tools, pipeline

client = TestClient(api.app)
topic = {"topic":"solar energy"}
record = tools._paper(title="太阳能", authors=["Example"], doi="10.1/PV", source="Crossref")
result = dict(**topic, papers=[record], report="sample", feedback="score")


class ResearchTests(unittest.TestCase):
    def setUp(self):
        for queue in api.recent.values():
            queue.clear()

    def account(self, name):
        body = dict(name=name, email=name+"@example.org", password="only-testing")
        response = client.post("/api/auth/signup",json=body)
        self.assertEqual(response.status_code,200)
        self.assertNotIn("password",response.text)
        return body, {"Authorization":"Bearer "+response.json()["token"]}

    def test_credentials(self):
        body, headers = self.account("Alice")
        self.assertEqual(client.get("/api/auth/me",headers=headers).json()["user"]["email"],"alice@example.org")
        self.assertEqual(client.post("/api/auth/signup",json=body).status_code,400)
        self.assertEqual(client.post("/api/auth/login",json=body).status_code,200)
        self.assertEqual(client.post("/api/auth/login",json=dict(body,password="incorrect")).status_code,401)
        self.assertEqual(client.post("/api/auth/logout",headers=headers).status_code,200)
        self.assertEqual(client.get("/api/auth/me",headers=headers).status_code,401)

    def test_expired(self):
        _, h = self.account("Expiry")
        with auth._connection() as c:
            c.execute("UPDATE sessions SET expires_at='2001'")
        self.assertEqual(client.get("/api/history",headers=h).status_code,401)

    @patch("api.run_research_pipeline",return_value=result)
    def test_privacy(self,run):
        _,a = self.account("First")
        _,b = self.account("Second")
        self.assertIsNone(client.post("/api/research",json=topic).json()["history_id"])
        self.assertEqual(client.post("/api/research",json=topic,headers=a).status_code,200)
        self.assertEqual(client.get("/api/history",headers=b).json()["items"],[])
        self.assertEqual(client.get("/api/history",headers=a).json()["items"][0]["papers"],[record])
        self.assertEqual(client.get("/api/history").status_code,401)
        self.assertEqual(client.post("/api/research",json=topic,headers={"Authorization":"Bearer bogus"}).status_code,401)
        self.assertEqual(run.call_count,2)

    def test_validation(self):
        for data in [{},{"topic":"  a "},{"topic":"x"*501},dict(topic,max_papers=4),dict(topic,max_papers=31)]:
            self.assertEqual(client.post("/api/research",json=data).status_code,422)

    @patch("api.run_research_pipeline",side_effect=ValueError("secret"))
    def test_error(self,run):
        response=client.post("/api/research",json=topic)
        self.assertEqual(response.status_code,502)
        self.assertNotIn("secret",response.text)

    @patch("api.run_research_pipeline",return_value=result)
    def test_limit(self,run):
        for _ in range(6):
            self.assertEqual(client.post("/api/research",json=topic).status_code,200)
        self.assertEqual(client.post("/api/research",json=topic).status_code,429)

    def test_concurrent_health(self):
        with ThreadPoolExecutor(8) as pool:
            self.assertTrue(all(pool.map(lambda _:client.get("/api/health").json()=={"status":"ok"},range(60))))

    def test_static(self):
        self.assertIn('id="root"',client.get("/").text)
        for path in ["/.env","/researchmind.db","/api.py"]:
            self.assertEqual(client.get(path).status_code,404)

    def test_normalization(self):
        self.assertEqual(tools._openalex_abstract({"b":[1],"a":[0]}),"a b")
        self.assertEqual(tools._normalise_doi("https://doi.org/ABC"),"abc")
        self.assertIsNone(tools._paper(title="X",url="javascript:void(0)",source="test"))
        self.assertFalse(tools._is_paper_landing_page("Test","https://example.org/"))
        self.assertNotIn("|",pipeline._repair_malformed_tables("| A | B |"))

    def test_discovery(self):
        with patch("tools._semantic_scholar",side_effect=tools.requests.Timeout),patch("tools._openalex",return_value=[record]),patch("tools._crossref",return_value=[dict(record,authors=[],abstract="snippet")]),patch("tools._library_results",return_value=[]):
            self.assertEqual(tools.discover_papers("energy"),[record])

    @patch("pipeline.discover_papers",return_value=[])
    def test_empty(self,search):
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=AssertionError):
            self.assertIn("not scored",pipeline.run_research_pipeline("topic")["feedback"])

    @patch("pipeline.discover_papers",return_value=[record])
    def test_pipeline(self,search):
        steps=[]
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=["report","review"]) as call:
            data=pipeline.run_research_pipeline(" topic ",5,lambda step,state:steps.append(step))
            self.assertEqual(steps,["search","reader","writer","critic"])
            self.assertEqual(data["feedback"],"review")
            self.assertIn("太阳能",call.call_args.args[0]["research"])
            self.assertIn("research",pipeline.critic_chain.first.input_variables)

    @patch("tools._request_json")
    def test_index_formats(self,request):
        request.return_value={"data":[{"title":"One","externalIds":{"DOI":"10.1/abc"},"authors":[{"name":"A"}]}]}
        self.assertEqual(tools._semantic_scholar("one",5)[0]["authors"],["A"])
        request.return_value={"results":[{"title":"Two","doi":"10.1/two","abstract_inverted_index":{"sun":[0]}}]}
        self.assertEqual(tools._openalex("two",5)[0]["abstract"],"sun")
        article={"type":"journal-article","title":["Three"],"DOI":"10.1/three","published-online":{"date-parts":[[2018]]}}
        request.return_value={"message":{"items":[article,{"type":"book"}]}}
        self.assertEqual([p["year"] for p in tools._crossref("three",5)],[2018])
        request.return_value={"message":article}
        self.assertEqual(tools._crossref_doi_metadata("10.1/three")["title"],"Three")

    @patch("tools.requests.get")
    def test_publisher(self,get):
        get.return_value.text='<meta name="citation_author" content="Q"><meta name="citation_publication_date" content="2021-01-12">'
        url="https://dl.acm.org/doi/10.1/example"
        self.assertTrue(tools._is_paper_landing_page("Example",url))
        paper=tools._paper(title="Example",source="ACM",url=url)
        enriched=tools._enrich_library_paper(paper)
        self.assertEqual(enriched["year"],2021)
        self.assertEqual(enriched["authors"],["Q"])

    @patch("tools._semantic_scholar",return_value=[dict(record,title="Energy conversion")])
    @patch("tools._openalex",return_value=[])
    @patch("tools._crossref",side_effect=tools.requests.Timeout)
    def test_metadata(self,*mocks):
        self.assertEqual(tools._metadata_from_title("Energy conversion")["authors"],["Example"])
        self.assertEqual(tools._metadata_from_title("Fish migration"),{})

    @patch("pipeline.discover_papers",return_value=[record])
    def test_review_failure(self,search):
        import httpx
        from groq import APIConnectionError
        failure=APIConnectionError(request=httpx.Request("POST","https://example.org"))
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=["report",failure,failure]), patch("pipeline.time.sleep"):
            data=pipeline.run_research_pipeline("solar")
            self.assertEqual(data["report"],"report")
            self.assertIn("unavailable",data["feedback"])

    @patch("pipeline.time.sleep")
    @patch("pipeline.discover_papers",return_value=[record])
    def test_review_throttle(self,search,sleep):
        import httpx
        from groq import RateLimitError
        response=httpx.Response(429,headers={"retry-after":"15"},request=httpx.Request("POST","https://example.org"))
        failure=RateLimitError("busy",response=response,body=None)
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=["report",failure,"Score: 8/10"]) as invoke:
            data=pipeline.run_research_pipeline("solar")
            sleep.assert_called_once_with(16)
            self.assertEqual(data["feedback"],"Score: 8/10")
            self.assertEqual(invoke.call_args_list[1],invoke.call_args_list[2])
        response.headers["retry-after"]="3600"
        sleep.reset_mock()
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=["report",failure]):
            data=pipeline.run_research_pipeline("solar")
            sleep.assert_not_called()
            self.assertEqual(data["report"],"report")
            self.assertIn("usage limit",data["feedback"])

    @patch("api.review_report", return_value="Score: 8/10")
    @patch("api.run_research_pipeline", return_value=dict(result,feedback="The AI review is temporarily unavailable."))
    def test_retry_owned(self,run,review):
        _,a=self.account("RetryUser")
        _,b=self.account("OtherUser")
        saved=client.post("/api/research",json=topic,headers=a).json()
        body={"history_id":saved["history_id"]}
        for headers,status in [({},401),(b,404),(a,200),(a,200)]:
            self.assertEqual(client.post("/api/review",json=body,headers=headers).status_code,status)
        self.assertEqual(client.get("/api/history",headers=a).json()["items"][0]["feedback"],"Score: 8/10")
        review.assert_called_once()
        run.assert_called_once()

    @patch("api.review_report",return_value="Score: 7/10")
    def test_retry_guest(self,review):
        self.assertEqual(client.post("/api/review",json=dict(result,papers=[])).status_code,422)
        self.assertEqual(client.post("/api/review",json=result).json()["feedback"],"Score: 7/10")
        review.assert_called_once()
        self.assertEqual(client.get("/api/history").status_code,401)

    def test_queue(self):
        import asyncio
        import time
        events=[]
        def run(i):
            events.append(i)
            time.sleep(.03)
            events.append(i)
        async def overlap():
            with patch.object(api,"provider_queue",asyncio.Lock()):
                await asyncio.gather(*(api.queued_call(run,i) for i in range(3)))
        asyncio.run(overlap())
        self.assertEqual(events,[0,0,1,1,2,2])

    @patch("pipeline.time.sleep")
    @patch("pipeline.discover_papers",return_value=[record])
    def test_writer_throttle(self,search,sleep):
        import httpx
        from groq import RateLimitError
        response=httpx.Response(429,headers={"retry-after":"3"},request=httpx.Request("POST","https://example.org"))
        failure=RateLimitError("busy",response=response,body=None)
        with patch.object(pipeline.writer_chain.__class__,"invoke",side_effect=[failure,"report","review"]):
            data=pipeline.run_research_pipeline("solar")
        sleep.assert_called_once_with(4)
        self.assertEqual(data["feedback"],"review")
