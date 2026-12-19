"""Run with python -m unittest test_chat from backend. No live LLM or MySQL."""
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import ai
from app.database import Base
from app.models.chat import Message, PendingAction
from app.models.lab import Lab
from app.models.equipment import Equipment
from app.models.user import User
from app.models.reservation import Reservation
from app.services import agent_tools, booking_assistant


class ChatTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(engine, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([User(name=n, username=n, role="student", password="x") for n in ("a", "b")])
            db.add(Lab(name="化学实验室"))
            db.add(Lab(name="物理实验室", location="3号楼", open_time="17:00", close_time="21:00"))
            db.flush()
            db.add(Equipment(name="分光计", lab_id=2))
        self.uid = 1
        self.calls = []

        def database():
            with self.sessions() as session:
                yield session

        def user(db=ai.database):
            return db.get(User, self.uid)

        async def stream(owner, history, proposals):
            self.calls.append(history)
            if history[-1].content == "预约":
                tool = next(t for t in agent_tools.build_tools(owner, proposals)
                            if t.name == "create_lab_reservation")
                result = tool.invoke(dict(lab_id=1, date="2099-12-31", start_time="10:00", end_time="12:00"))
                self.assertTrue(json.loads(result)["ok"])
            if history[-1].content == "失败":
                yield dict(type="error", message="失败")
                return
            yield dict(type="token", content="回答")
            yield dict(type="done")

        for obj, attr, value in [(ai.chat, "SessionLocal", self.sessions),
                                 (agent_tools, "SessionLocal", self.sessions),
                                 (booking_assistant, "SessionLocal", self.sessions),
                                 (ai.agent_service, "stream_model", stream)]:
            mock = patch.object(obj, attr, value)
            mock.start()
            self.addCleanup(mock.stop)
        app = FastAPI()
        app.include_router(ai.router)
        app.dependency_overrides[ai.get_db] = database
        app.dependency_overrides[ai.get_current_user] = user
        self.client = TestClient(app)

    def send(self, message, cid=None, rid=None):
        res = self.client.post("/ai/chat/stream", json=dict(message=message, conversation_id=cid,
                                                           request_id=rid or str(uuid4())))
        self.assertEqual(res.status_code, 200, res.text)
        events = [json.loads(line[6:]) for line in res.text.splitlines() if line]
        self.assertIn(events[-1]["type"], ("done", "reload"), events)
        return events[0]["conversation_id"]

    def test_chat(self):
        rid = str(uuid4())
        cid = self.send("你好", rid=rid)
        self.assertEqual(cid, self.send("你好", rid=rid))
        self.assertEqual(len(self.calls), 1)
        for i in range(12):
            self.send(str(i), cid)
        self.assertEqual(len(self.calls[-1]), 21)
        self.assertEqual(self.calls[-1][0].content, "1")
        self.send("独立会话")
        self.assertEqual(len(self.calls[-1]), 1)
        url = f"/ai/conversations/{cid}"
        self.client.patch(url, json={"title": "新标题"})
        data = self.client.get(url+"/messages").json()["data"]
        self.assertEqual(data["title"], "新标题")
        self.assertEqual(len(data["messages"]), 26)
        self.uid = 2
        self.assertEqual(self.client.get(url+"/messages").status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.uid = 1
        self.client.delete(url)
        self.assertEqual(self.client.get(url+"/messages").status_code, 404)

    def test_confirmation(self):
        cid = self.send("预约")
        rows = self.client.get(f"/ai/conversations/{cid}/messages").json()["data"]["messages"]
        url = "/ai/actions/%s/confirm" % rows[-1]["action"]["id"]
        with self.sessions() as db:
            self.assertEqual(db.query(Reservation).count(), 0)
        self.uid = 2
        self.assertEqual(self.client.post(url).status_code, 404)
        self.uid = 1
        for _ in range(2):
            self.assertEqual(self.client.post(url).json()["data"]["result_id"], 1)
        with self.sessions() as db:
            self.assertEqual(db.query(Reservation).count(), 1)

    def test_interrupted_and_failed(self):
        cid = self.send("旧问题")
        with self.sessions.begin() as db:
            answer = db.query(Message).filter_by(role="assistant").one()
            answer.status = "streaming"
        payload = dict(message="失败", conversation_id=cid, request_id=str(uuid4()))
        self.assertEqual(self.client.post("/ai/chat/stream", json=payload).status_code, 409)
        with self.sessions.begin() as db:
            answer = db.query(Message).filter_by(role="assistant").one()
            answer.create_time = datetime.now() - timedelta(minutes=5)
        result = self.client.post("/ai/chat/stream", json=payload)
        self.assertIn('"type": "error"', result.text)
        self.send("新问题", cid)
        self.assertEqual(len(self.calls[-1]), 1)
        with self.sessions() as db:
            self.assertEqual([m.status for m in db.query(Message).filter_by(role="assistant")
                              .order_by(Message.id)], ["interrupted", "failed", "completed"])

    def test_expired_and_cancelled(self):
        cid = self.send("预约")
        self.send("预约", cid)
        with self.sessions.begin() as db:
            first, second = db.query(PendingAction).order_by(PendingAction.id).all()
            self.assertEqual(first.status, "cancelled")
            second.expire_time = datetime.now() - timedelta(minutes=1)
            ids = first.id, second.id
        for aid, state in zip(ids, ("cancelled", "expired")):
            result = self.client.post(f"/ai/actions/{aid}/confirm")
            self.assertEqual(result.json()["data"]["status"], state)
        with self.sessions() as db:
            self.assertEqual(db.query(Reservation).count(), 0)

    def latest(self, cid):
        return self.client.get(f"/ai/conversations/{cid}/messages").json()["data"]["messages"][-1]

    def test_physics_booking_without_llm(self):
        tomorrow = (datetime.now() + timedelta(days=1)).date().isoformat()
        cid = self.send("帮我预约明天的物理实验室")
        first = self.latest(cid)
        self.assertIsNone(first["action"])
        self.assertEqual(first["booking"]["date"], tomorrow)
        self.assertEqual(first["booking"]["slots"][0], "17:00-18:00")
        self.send("17:00-18:30", cid)
        action = self.latest(cid)["action"]
        self.assertEqual((action["date"], action["lab_id"], action["end_time"]), (tomorrow, 2, "18:30"))
        with self.sessions() as db:
            self.assertEqual(db.query(Reservation).count(), 0)
        self.assertEqual(self.calls, [])

    def test_location_equipment_and_direct_time(self):
        cid = self.send("帮我预约明天的物理实验室3号楼")
        self.assertEqual(self.latest(cid)["booking"]["lab_id"], 2)
        self.send("帮我预约明天的物理实验室，分光计", cid)
        self.send("18：00到19：00", cid)
        self.assertEqual(self.latest(cid)["action"]["equipment_name"], "分光计")
        for msg in ["帮我预约2099-12-20 17:00-18:30的物理实验室", "帮我预约物理实验室，2099-12-20 17:00-18:30的"]:
            action = self.latest(self.send(msg))["action"]
            self.assertEqual((action["date"], action["start_time"]), ("2099-12-20", "17:00"))
        self.assertFalse(self.calls)

    def test_slots_recheck_and_validation(self):
        cid = self.send("预约明天的物理实验室")
        prompt = self.latest(cid)["booking"]
        with self.sessions.begin() as db:
            db.add(Reservation(lab_id=2, date=prompt["date"], user_id=2, status=1,
                               start_time="17:00", end_time="18:00"))
        self.send(prompt["slots"][0], cid)
        rejected = self.latest(cid)
        self.assertIn("已被预约", rejected["content"])
        self.assertIsNone(rejected["action"])
        self.assertNotIn(prompt["slots"][0], rejected["booking"]["slots"])
        self.send("14:00-16:00", cid)
        self.assertIn("17:00", self.latest(cid)["content"])
        self.assertIsNone(self.latest(cid)["action"])
        self.send("19:00-20:00", cid)
        self.assertEqual(self.latest(cid)["action"]["status"], "pending")
        self.assertFalse(self.calls)

    def test_selection_is_conversation_scoped(self):
        self.send("预约明天的物理实验室")
        cid = self.send("17:00-18:00")
        self.assertIsNone(self.latest(cid)["action"])
        self.assertEqual(len(self.calls), 1)
