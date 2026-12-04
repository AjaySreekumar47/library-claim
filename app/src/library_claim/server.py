"""Local FastAPI application. Credentials stay exclusively in the process environment."""
import os
import asyncio
import httpx
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .live import LiveBridge, key_available, safe_live_error
from .store import Conflict, Store
from .catalog import catalog_provider
from .packet import ClaimPacket
from .pricing import PricingRequest, OfferProvider, price_packet
from .measurement import MeasurementRequest
from .planar import PlanarRequest
from .telemetry import measured
from .demo_evidence import DemoEvidence
from .tester_pricing import TesterPriceRequest,check as tester_price_check


class BrowserAssets(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # Windows registry MIME associations differ between user accounts.
        # Worklet/module loading requires a JavaScript MIME type.
        if path.endswith('.js') and response.status_code == 200:
            response.headers['Content-Type'] = 'text/javascript; charset=utf-8'
        return response


class CreateSweep(BaseModel):
    device: str = Field(default="", max_length=250)


class ManualEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: str = Field(min_length=1, max_length=100)
    expected_revision: int = Field(strict=True, ge=0)
    action: str
    args: dict


def create_app(data_dir=None):
    app = FastAPI(title="Library contents sweep", docs_url=None, redoc_url=None)
    store = Store(Path(data_dir or os.getenv("LIBRARY_DATA_DIR", "data")))
    app.state.store = store
    demo_evidence = DemoEvidence(store)
    sockets = {}
    pricing_busy = set()
    origins = set(os.getenv("LIBRARY_ORIGINS", "http://127.0.0.1:4180,http://localhost:4180").split(","))
    static = Path(__file__).parent / "static"

    @app.get('/tester')
    async def tester_page():
        return FileResponse(static/'tester.html')

    @app.post('/api/sweeps/{sid}/tester-pricing')
    async def tester_pricing(sid:str,body:TesterPriceRequest):
        if sid in sockets:raise HTTPException(409,'Stop voice before the separate tester check')
        snapshot=store.state(sid)
        if snapshot['revision']!=body.expected_revision:raise Conflict('Inventory changed')
        with measured(lambda e:store.record_telemetry(sid,e),'tester_pricing') as event:
            async with httpx.AsyncClient(timeout=8,follow_redirects=False) as client:
                provider=OfferProvider(client)
                try:
                    async with asyncio.timeout(25):
                        result=await tester_price_check(ClaimPacket.model_validate(snapshot['packet']),body,provider)
                except TimeoutError:
                    from .packet import TesterPriceCheck
                    from .store import utc_now
                    result=TesterPriceCheck(record_id=body.record_id,isbn=body.isbn,verified_at=utc_now(),
                        country=snapshot['packet']['sweep']['country'],currency=snapshot['packet']['sweep']['currency'],
                        reason='Tester price check exceeded 25 seconds; no supported result saved.',provider_usage=provider.usage)
                finally:event['provider_requests']=provider.usage
        return {'state':store.save_tester_price(sid,body.expected_revision,result)}

    @app.middleware("http")
    async def same_origin(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") not in origins:
            return Response("Same-origin browser request required", status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; frame-ancestors 'none'"
        return response

    @app.exception_handler(KeyError)
    async def not_found(request, exc):
        return Response("Not found", status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return Response("Inventory changed; refresh and retry the intended edit", status_code=409)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return Response("Invalid edit or missing/changed evidence", status_code=400)

    async def publish(sid):
        ws = sockets.get(sid)
        if ws:
            await ws.send_json({"type": "state", "state": store.state(sid)})

    @app.get("/api/config")
    async def config():
        return {"has_api_key": key_available(), "live_model": os.getenv("LIBRARY_LIVE_MODEL", "gemini-3.8-live"),"has_price_provider":bool(os.getenv('LIBRARY_EBAY_ACCESS_TOKEN'))}

    @app.post("/api/sweeps")
    async def create(body: CreateSweep):
        return store.create(body.device)

    @app.post('/api/demos')
    async def begin_demo(body: CreateSweep):
        return demo_evidence.begin(body.device)

    @app.post('/api/sweeps/{sid}/demo-finish')
    async def finish_demo(sid: str):
        for _ in range(30):
            if sid not in sockets:break
            await asyncio.sleep(.1)
        if sid in sockets:raise HTTPException(409,'Stop voice and wait for the live session to finish')
        return {'demo':demo_evidence.finish(sid),'state':store.state(sid)}

    @app.get('/api/sweeps/{sid}/demo-export')
    async def export_demo(sid: str):
        return FileResponse(demo_evidence.bundle_path(sid),media_type='application/zip',filename='small-live-demo.zip')

    @app.get("/api/sweeps/{sid}")
    async def state(sid: str):
        return store.state(sid)

    @app.post("/api/sweeps/{sid}/edits")
    async def edit(sid: str, body: ManualEdit):
        result = store.apply(sid, "manual:" + body.operation_id, body.expected_revision, body.action, body.args, actor="manual")
        await publish(sid)
        return {**result, "state": store.state(sid)}

    @app.post("/api/sweeps/{sid}/frames")
    async def frame(sid: str, request: Request):
        image = bytearray()
        async for chunk in request.stream():
            image.extend(chunk)
            if len(image) > 1_500_000:
                raise HTTPException(413, "Frame too large")
        return store.save_frame(sid, bytes(image), request.headers.get('x-capture-session', ''), request.headers.get('x-capture-elapsed-s'))

    @app.get("/api/sweeps/{sid}/frames/{ref}")
    async def evidence(sid: str, ref: str):
        return FileResponse(store.frame_path(sid, ref), media_type="image/jpeg")

    @app.get("/api/sweeps/{sid}/export")
    async def export(sid: str):
        return Response(store.export(sid), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="library-claim-partial.zip"'})

    @app.get('/api/sweeps/{sid}/capture-export')
    async def capture_export(sid: str):
        return Response(store.export(sid, all_frames=True), media_type='application/zip', headers={'Content-Disposition':'attachment; filename="library-sweep-all-frames.zip"'})

    @app.post('/api/sweeps/{sid}/measurements')
    async def measurements(sid: str, body: PlanarRequest):
        if sid in sockets:raise HTTPException(409,'Stop voice before annotating saved evidence')
        try:
            result=store.estimate_measurements(sid, body)
        except Conflict:
            raise HTTPException(409, f'Measurement revision {body.expected_revision} is stale; current revision is {store.state(sid)["revision"]}. Marks are retained; wait for the inventory refresh and Compute again.')
        except ValueError as error:
            raise HTTPException(422, str(error))
        await publish(sid)
        return {'state':result}

    @app.post('/api/sweeps/{sid}/books/{rid}/catalog')
    async def catalog(sid: str, rid: str):
        packet = ClaimPacket.model_validate(store.state(sid)['packet'])
        book = next((b for b in packet.books if b.id == rid), None)
        if book is None or not book.title.strip():
            raise HTTPException(400, 'A readable title is required')
        check = await catalog_provider.verify(book, lambda event: store.record_telemetry(sid,event))
        accepted = store.save_catalog_check(sid, check)
        await publish(sid)
        return {'accepted': accepted, 'state': store.state(sid)}

    @app.post('/api/sweeps/{sid}/pricing')
    async def pricing(sid: str, body: PricingRequest):
        if sid in pricing_busy:
            raise HTTPException(409, 'Pricing already running')
        snapshot = store.state(sid)
        if snapshot['revision'] != body.expected_revision:
            raise Conflict('Inventory changed')
        pricing_busy.add(sid)
        try:
            with measured(lambda event:store.record_telemetry(sid,event), 'pricing_retrieval_and_matching') as event:
                async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                    provider = OfferProvider(client)
                    try:
                        async with asyncio.timeout(300):
                            packet = await price_packet(ClaimPacket.model_validate(snapshot['packet']), body, provider)
                    finally:
                        event['provider_requests'] = provider.usage
            store.save_pricing(sid, body.expected_revision, packet)
            await publish(sid)
            return {'state': store.state(sid)}
        except TimeoutError:
            raise HTTPException(504, 'Pricing deadline exceeded; prior packet retained') from None
        finally:
            pricing_busy.discard(sid)

    @app.post('/api/sweeps/{sid}/measurement-assessment')
    async def measurement_assessment(sid: str, body: MeasurementRequest):
        result = store.assess_measurements(sid, body)
        await publish(sid)
        return {'state': result}

    @app.websocket("/api/sweeps/{sid}/live")
    async def live(websocket: WebSocket, sid: str):
        if websocket.headers.get("origin") not in origins:
            await websocket.close(code=1008)
            return
        try:
            store.state(sid)
        except KeyError:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        if sid in sockets:
            await websocket.send_json({"type": "error", "message": "This sweep already has a live connection."})
            await websocket.close(code=1008)
            return
        sockets[sid] = websocket
        bridge = LiveBridge(websocket, store, sid, publish)
        try:
            await publish(sid)
            await bridge.run()
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            # SDK exception strings can contain request metadata; do not echo/log them.
            try:
                await websocket.send_json({"type": "error", "message": safe_live_error(exc, bridge.stage)})
            except Exception:
                pass
        finally:
            sockets.pop(sid, None)
            try:
                await websocket.close()
            except Exception:
                pass

    @app.get("/")
    async def home():
        return FileResponse(static / "index.html")

    app.mount("/static", BrowserAssets(directory=static), name="static")
    return app
