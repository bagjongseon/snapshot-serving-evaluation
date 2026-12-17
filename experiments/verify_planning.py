"""Check V2 planning decisions with independent synthetic examples."""
import json

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _local import channel, cli, require


def planning(args, mock, report):
    import hotel_ad_v2_pb2 as pb
    import hotel_ad_v2_pb2_grpc as rpc
    from v2.planning import PlanningEngine
    from v2.services import PlanningService
    from v2.vllm import VllmTurnExtractor

    report.update(fixture="synthetic-v1", token_count=80, rpc_timeout_s=15)
    suggestion = {}

    def chat(path, body, event):
        if path == "/tokenize":
            return {"count": 80}
        require(path == "/v1/chat/completions", "Unexpected HTTP route")
        data = json.loads(body)
        require(data["response_format"]["type"] == "json_schema", "Missing schema")
        content = json.dumps({"updates": suggestion}, ensure_ascii=False)
        message = {"role": "assistant", "content": content}
        return {"id": "offline", "object": "chat.completion", "model": "synthetic", "created": 0,
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}

    mock.reply = chat
    adapter = VllmTurnExtractor(mock.url, "synthetic", api_key="synthetic")
    require(adapter.base_url == mock.url, "Unsafe planning endpoint")
    service = PlanningService(PlanningEngine(adapter))

    def register(server):
        rpc.add_PlanningAgentServiceServicer_to_server(service, server)

    target = pb.PLANNING_STEP_TARGET_AUDIENCE
    benefit = pb.PLANNING_STEP_LODGING_SERVICE
    photo = pb.PLANNING_STEP_SELLING_POINTS
    category = pb.PLANNING_STEP_LODGING_TYPE
    no_perks = {"lodging_service": ["없음"]}
    readers = {"target_audience": "독서 모임"}
    multi = {"lodging_type": 1, "location": "가상 해안", "lodging_name": "모래별"}
    # Label, initial step, input, proposed values, accepted values, next step, status.
    scenarios = [
        ("1", target, "추천에 맡길게요", readers, {}, target, "AMBIGUOUS"),
        ("2", photo, "", {}, {}, benefit, "NOT_APPLICABLE"),
        ("2b", benefit, "사진을 첨부했습니다", no_perks, {}, benefit, "AMBIGUOUS"),
        ("3", category, "가상 해안에 자리한 모래별 호텔입니다", multi,
         {"lodging_type": 1}, pb.PLANNING_STEP_LODGING_INFORMATION, "VALID"),
        ("4", benefit, "별도 서비스는 없습니다.", no_perks, no_perks, pb.PLANNING_STEP_MOOD, "VALID"),
        ("5", target, "독서 모임 회원들에게 소개할래요", readers, readers, pb.PLANNING_STEP_AD_COPY, "VALID"),
    ]
    with channel(register) as client:
        stub = rpc.PlanningAgentServiceStub(client)
        for label, initial, text, suggestion, expected, next_step, status in scenarios:
            event = initial == photo
            brief = pb.AdvertisementBrief()
            if initial != category:
                brief.lodging_type = 1
                brief.lodging_name = "모래별"
                brief.location = "가상 해안"
                brief.selling_points.append("열람실")
            if initial == target:
                brief.lodging_service.append("자전거 대여")
                brief.mood = "산뜻함"
                brief.color_preference = "민트"
            req = pb.ProcessTurnRequest(request_id=f"scenario-{label}", session_id="offline",
                    state_revision=7, current_step=initial, brief=brief, user_message=text,
                    original_image_uploaded=initial != category,
                    event_type=pb.TURN_EVENT_TYPE_IMAGE_UPLOADED if event else pb.TURN_EVENT_TYPE_USER_MESSAGE)
            row = dict(case=label, passed=False)
            report["records"].append(row)
            cursor = len(mock.events)
            result = stub.ProcessTurn(req, timeout=15)
            paths = [entry["path"] for entry in mock.events[cursor:]]
            patch = result.brief_updates
            accepted = {}
            for field, value in patch.ListFields():
                accepted[field.name] = list(value.values) if field.name == "lodging_service" else value.set_value
            row.update(applied=list(accepted), blocked=sorted(set(suggestion)-set(accepted)),
                       http_calls=len(paths), next_step=pb.PlanningStep.Name(result.next_step),
                       status=pb.AnswerStatus.Name(result.answer_status))
            checks = dict(
                patch=accepted == expected, step=result.next_step == next_step,
                status=row["status"] == "ANSWER_STATUS_" + status,
                identity=(result.request_id, result.session_id, result.state_revision)
                         == (req.request_id, req.session_id, req.state_revision),
                pending=bool(result.assistant_message) and not result.is_complete,
                calls=paths == ([] if event else ["/tokenize", "/v1/chat/completions"]),
            )
            row["failed_checks"] = [key for key, ok in checks.items() if not ok]
            row["passed"] = all(checks.values())
            print(label, "PASS" if row["passed"] else row["failed_checks"], "HTTP", len(paths))
    require(all(row["passed"] for row in report["records"]), "Planning check failed")


if __name__ == "__main__":
    cli(planning, "Run six synthetic planning cases via local gRPC and mock HTTP only.")
