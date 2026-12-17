"""Compare two actual V2 editor settings against one local HTTP responder."""
import argparse
import base64
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from io import BytesIO
from statistics import mean
from threading import Barrier

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _local import channel, cli, require


def options(parser):
    def positive_int(raw):
        value = int(raw)
        if not 1 <= value <= 100:
            raise argparse.ArgumentTypeError("Choose 1..100 pairs")
        return value

    def seconds(raw):
        value = float(raw)
        if not 0.01 <= value <= 5:
            raise argparse.ArgumentTypeError("Choose 0.01..5 seconds")
        return value

    parser.add_argument("--repeats", type=positive_int, default=10, help="Measured pairs (default 10)")
    parser.add_argument("--delay", type=seconds, default=1.0, help="Mock seconds per call (default 1)")


def png(size, color):
    from PIL import Image
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def measure(stub, requests, pool, mock, record):
    # Only client threads rendezvous. The HTTP handler never waits for peers.
    gate = Barrier(4, timeout=10)

    def call(req):
        gate.wait()
        sent = time.perf_counter()
        try:
            answer = stub.GenerateDraft(req, timeout=30)
            return sent, time.perf_counter(), answer, None
        except Exception as exc:
            return sent, time.perf_counter(), None, type(exc).__name__

    from PIL import Image
    cursor = len(mock.events)
    pending = [pool.submit(call, r) for r in requests]
    zero = time.perf_counter()
    gate.wait()
    replies = [f.result() for f in pending]
    details = record["requests"] = []
    for req, (sent, done, answer, error) in zip(requests, replies):
        valid = False
        if answer is not None:
            try:
                with Image.open(BytesIO(answer.image_bytes)) as im:
                    im.load()
                    valid = (im.size == (1080, 1350) and im.format == "PNG"
                             and answer.image_mime_type == "image/png"
                             and im.info.get("generation_provider") == "openai_image_edit"
                             and all(getattr(answer, k) == getattr(req, k) for k in
                                     ("request_id", "draft_id", "session_id", "direction", "generation_round")))
            except Exception as exc:
                error = type(exc).__name__
        details.append(dict(direction=req.direction, sent_s=sent-zero, completed_s=done-zero,
                            valid=valid, error=error))
    events = mock.events[cursor:]
    spans = [(e["start"]-zero, e["end"]-zero) for e in events]
    peak = max((sum(a <= t < b for a, b in spans) for t, _ in spans), default=0)
    record.update(http_intervals_s=spans, peak=peak, calls=len(events),
                  successes=sum(r["valid"] for r in details))
    require(len(events) == 3 and record["successes"] == 3, "Invalid draft response or HTTP count")
    require(1 <= peak <= record["limit"], "Editor concurrency exceeded")
    times = sorted(r["completed_s"] for r in details)
    record.update(first_s=times[0], total_s=times[-1])


def benchmark(args, mock, report):
    import hotel_ad_v2_pb2 as pb
    import hotel_ad_v2_pb2_grpc as rpc
    from v2.config import Settings
    from v2.draft import DraftEngine
    from v2.services import DraftService

    report.update(limits=[1, 3], repeats=args.repeats, delay_s=args.delay, warmups_per_limit=1,
                  profile="reference-parameters" if (args.repeats, args.delay) == (10, 1) else "custom",
                  fixture="synthetic-v1", rpc_timeout_s=30)
    encoded = base64.b64encode(png((1152, 1440), "seagreen")).decode()

    def edit(path, body, event):
        require(path == "/v1/images/edits" and b"\x89PNG" in body, "Expected a local image edit")
        time.sleep(args.delay)
        return {"data": [{"b64_json": encoded}]}

    mock.reply = edit
    photo = png((960, 720), "slateblue")
    brief = pb.AdvertisementBrief(lodging_type=1, lodging_name="모래별", location="가상 해안",
                                 selling_points=["열람실"], lodging_service=["자전거 대여"],
                                 target_audience="독서 모임", mood="산뜻함",
                                 color_preference="민트", ad_copy="책과 머무는 주말")
    requests = [pb.GenerateDraftRequest(request_id=f"sample-{n}", session_id="demo",
                draft_id=f"panel-{n}", generation_round=1, is_regeneration=False, direction=n,
                brief=brief, original_image_bytes=photo, image_mime_type="image/png") for n in (1, 2, 3)]
    with ExitStack() as stack:
        stubs = {}
        for limit in (1, 3):
            settings = Settings(openai_base_url=mock.url, openai_api_key="synthetic",
                                image_max_concurrency=limit, model_mode="live")
            require(settings.openai_base_url == mock.url and settings.image_max_concurrency == limit,
                    "Unsafe image settings")
            service = DraftService(DraftEngine(settings=settings, fake=False))
            def register(server, handler=service):
                rpc.add_DraftImageServiceServicer_to_server(handler, server)
            client = stack.enter_context(channel(register))
            stubs[limit] = rpc.DraftImageServiceStub(client)
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=3))
        for pair in range(args.repeats + 1):
            for limit in ((1, 3) if pair % 2 else (3, 1)):
                row = dict(pair=pair, phase="measure" if pair else "warmup", limit=limit)
                report["records"].append(row)
                measure(stubs[limit], requests, pool, mock, row)
                print(row["phase"], pair, limit, "peak", row["peak"], "ok", row["successes"])
    report["mean_total_s"] = {k: mean(r["total_s"] for r in report["records"]
                                      if r["pair"] and r["limit"] == k) for k in stubs}


if __name__ == "__main__":
    cli(benchmark, "Local V2 image check only. Requires a reviewed source tree and V2 stubs.", options)
