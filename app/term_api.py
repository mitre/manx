import os
import pathlib
from shutil import which

from aiohttp import web
from aiohttp_jinja2 import template

from app.utility.base_service import BaseService
from app.service.auth_svc import check_authorization
from plugins.manx.app.term_svc import TermService


class TermApi(BaseService):

    def __init__(self, services):
        self.auth_svc = services.get('auth_svc')
        self.file_svc = services.get('file_svc')
        self.data_svc = services.get('data_svc')
        self.contact_svc = services.get('contact_svc')
        self.app_svc = services.get('app_svc')
        self.rest_svc = services.get('rest_svc')
        self.term_svc = TermService(services)

    async def _caller_access(self, request):
        """Return the caller's access groups, as core matches objects against them."""
        return dict(access=tuple(await self.auth_svc.get_permissions(request)))

    @check_authorization
    @template('manx.html')
    async def splash(self, request):
        """Render the terminal page with the sessions of agents the caller's access matches."""
        access = await self._caller_access(request)
        await self.term_svc.socket_conn.tcp_handler.refresh()
        try:
            sessions = [dict(id=s.id, info=a.paw, platform=a.platform, executors=a.executors)
                        for s in self.term_svc.socket_conn.tcp_handler.sessions
                        for a in await self.data_svc.locate('agents', match=dict(paw=s.paw, **access))]
            return dict(sessions=sessions, websocket=self.get_config('app.contact.websocket'))
        except Exception as e:
            print(e)

    @check_authorization
    async def get_sessions(self, request):
        """List the sessions of agents the caller's access matches."""
        access = await self._caller_access(request)
        await self.term_svc.socket_conn.tcp_handler.refresh()
        sessions = [dict(id=s.id, info=a.paw, platform=a.platform, executors=a.executors)
                    for s in self.term_svc.socket_conn.tcp_handler.sessions
                    for a in await self.data_svc.locate('agents', match=dict(paw=s.paw, **access))]
        return web.json_response(dict(sessions=sessions))

    @check_authorization
    async def sessions(self, request):
        """List the sessions whose paw names an agent the caller's access matches."""
        access = await self._caller_access(request)
        await self.term_svc.socket_conn.tcp_handler.refresh()
        sessions = [dict(id=s.id, info=s.paw) for s in self.term_svc.socket_conn.tcp_handler.sessions
                    if await self.data_svc.locate('agents', match=dict(paw=s.paw, **access))]
        return web.json_response(sessions)

    @check_authorization
    async def get_history(self, request):
        """List the terminal history of a paw; nothing unless it names an agent the caller's access matches."""
        data = dict(await request.json())
        access = await self._caller_access(request)
        if not await self.data_svc.locate('agents', match=dict(paw=data.get('paw'), **access)):
            return web.json_response([])
        history = [entry for entry in self.contact_svc.report['websocket'] if entry['paw'] == data.get('paw')]
        return web.json_response(history)

    @check_authorization
    async def get_abilities(self, request):
        """List the abilities the caller's access matches that this paw's agent can run; nothing unless the caller's access matches that agent."""
        data = dict(await request.json())
        access = await self._caller_access(request)
        agents = await self.data_svc.locate('agents', match=dict(paw=data['paw'], **access))
        abilities = await agents[0].capabilities(await self.data_svc.locate('abilities', match=access)) if agents else []
        return web.json_response(dict(abilities=[a.display for a in abilities]))

    async def dynamically_compile(self, headers):
        name, platform = headers.get('file'), headers.get('platform')
        architecture = headers.get('architecture', 'amd64')
        if which('go') is not None:
            plugin, file_path = await self.file_svc.find_file_path(name)
            ldflags = ['-s', '-w', '-X main.key=%s' % (self.generate_name(size=30),)]
            for param in ['contact', 'socket', 'http']:
                if param in headers:
                    sanitized = self.file_svc.sanitize_ldflag_value(param, headers[param])
                    ldflags.append('-X main.%s=%s' % (param, sanitized))
            output = str(pathlib.Path('plugins/%s/payloads' % plugin).resolve() / ('%s-%s' % (name, platform)))
            build_path, build_file = os.path.split(file_path)
            await self.file_svc.compile_go(platform, output, build_file, arch=architecture, ldflags=' '.join(ldflags), build_dir=build_path)
        return await self.app_svc.retrieve_compiled_file(name, platform)
