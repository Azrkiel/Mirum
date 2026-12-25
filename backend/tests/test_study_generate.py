import asyncio
import json
import unittest
from aiohttp import web
from cad_evaluations.cases import case_by_id
from cad_evaluations.study_generate import generate


class GenerateTests(unittest.IsolatedAsyncioTestCase):
    async def test_downloads_only_terminal_step_and_never_routes_repair(self):
        run = 'a'*32
        path = f'/download/{run}/step'
        calls = []
        async def post(req):
            calls.append(await req.json())
            return web.Response(content_type='text/event-stream', text='data: '+json.dumps({'step':'complete','status':'done','run_id':run,'downloads':{'step':True}})+'\n\n')
        async def get(req):
            return web.Response(body=b'exact STEP bytes')
        app = web.Application(); app.router.add_post('/generate', post); app.router.add_get(path,get)
        runner = web.AppRunner(app); await runner.setup()
        try:
            site = web.TCPSite(runner, '127.0.0.1', 0); await site.start()
            port = runner.addresses[0][1]
            for track, expected in [('design',('submitted',b'exact STEP bytes')),('repair',('unsupported',None))]:
                self.assertEqual(await generate(case_by_id('plate-01-'+track).brief(), port, 10), expected)
            self.assertEqual(len(calls),1)
            self.assertIn('mounts_mm',calls[0]['prompt'])
        finally:
            await runner.cleanup()
