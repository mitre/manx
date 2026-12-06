"""The terminal routes list sessions, history and abilities only for agents the caller's access matches."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp_jinja2
import jinja2
import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from app.objects.c_ability import Ability
from app.objects.c_agent import Agent
from app.objects.secondclass.c_executor import Executor
from app.service.data_svc import DataService
from app.service.rest_svc import RestService
from app.utility.base_world import BaseWorld
from plugins.manx.app.term_api import TermApi

RED = (BaseWorld.Access.RED, BaseWorld.Access.APP)
BLUE = (BaseWorld.Access.BLUE, BaseWorld.Access.APP)

# (caller's access, the paw of the caller's own agent, the paw of an agent of other access)
CALLERS = [
    pytest.param(RED, 'paw-red', 'paw-blue', id='red-caller'),
    pytest.param(BLUE, 'paw-blue', 'paw-red', id='blue-caller'),
]


class _Session:
    def __init__(self, session_id, paw):
        self.id, self.paw = session_id, paw


class _TcpHandler:
    def __init__(self, sessions):
        self.sessions = sessions

    async def refresh(self):
        return None


def _ability(ability_id, access):
    return Ability(ability_id=ability_id, name=ability_id, tactic='discovery', technique_id='T1033',
                   technique_name='System Owner/User Discovery', access=access,
                   executors=[Executor(name='sh', platform='linux', command='whoami')])


@pytest.fixture
async def term_api():
    data_svc = DataService()
    rest_svc = RestService()
    await data_svc.store(Agent(paw='paw-red', group='red', platform='linux', executors=['sh']))
    await data_svc.store(Agent(paw='paw-blue', group='blue', platform='linux', executors=['sh']))
    for ability_id, access in (('ability-red', BaseWorld.Access.RED), ('ability-blue', BaseWorld.Access.BLUE),
                               ('ability-app', BaseWorld.Access.APP), ('ability-hidden', BaseWorld.Access.HIDDEN)):
        await data_svc.store(_ability(ability_id, access))
    tcp_handler = _TcpHandler([_Session(1, 'paw-red'), _Session(2, 'paw-blue'), _Session(3, 'paw-gone')])
    contact_svc = SimpleNamespace(
        contacts=[SimpleNamespace(name='tcp', tcp_handler=tcp_handler)],
        report=dict(websocket=[dict(paw='paw-red', date='d1', cmd='whoami red'),
                               dict(paw='paw-blue', date='d2', cmd='whoami blue')]))
    auth_svc = MagicMock(get_permissions=AsyncMock(), check_permissions=AsyncMock(return_value=True))
    services = dict(auth_svc=auth_svc, data_svc=data_svc, contact_svc=contact_svc, file_svc=MagicMock(),
                    app_svc=MagicMock(), rest_svc=rest_svc)
    api = TermApi(services)
    api.get_config = MagicMock(return_value='ws://localhost:7012')
    return api


def _as(api, access, body=None):
    """A request from a caller holding this access."""
    api.auth_svc.get_permissions.return_value = list(access)
    return MagicMock(json=AsyncMock(return_value=body or {}))


def _body(response):
    return json.loads(response.text)


@pytest.mark.parametrize('access, own_paw, other_paw', CALLERS)
async def test_get_sessions_lists_only_agents_the_caller_matches(term_api, access, own_paw, other_paw):
    sessions = _body(await term_api.get_sessions(_as(term_api, access)))['sessions']
    assert [s['info'] for s in sessions] == [own_paw]


@pytest.mark.parametrize('access, own_paw, other_paw', CALLERS)
async def test_post_sessions_lists_only_agents_the_caller_matches(term_api, access, own_paw, other_paw):
    sessions = _body(await term_api.sessions(_as(term_api, access)))
    assert [s['info'] for s in sessions] == [own_paw]


@pytest.mark.parametrize('access, own_paw, other_paw', CALLERS)
async def test_splash_lists_only_agents_the_caller_matches(term_api, access, own_paw, other_paw):
    app = web.Application()
    aiohttp_jinja2.setup(app, loader=jinja2.DictLoader({'manx.html': '{{ sessions | map(attribute="info") | join(",") }}'}))
    _as(term_api, access)
    response = await term_api.splash(make_mocked_request('GET', '/plugin/manx/gui', app=app))
    assert response.text == own_paw


@pytest.mark.parametrize('access, own_paw, other_paw', CALLERS)
async def test_history_lists_only_agents_the_caller_matches(term_api, access, own_paw, other_paw):
    own = _body(await term_api.get_history(_as(term_api, access, dict(paw=own_paw))))
    assert [entry['paw'] for entry in own] == [own_paw]
    assert _body(await term_api.get_history(_as(term_api, access, dict(paw=other_paw)))) == []


@pytest.mark.parametrize('access, own_paw, other_paw', CALLERS)
async def test_abilities_list_nothing_for_an_agent_of_other_access(term_api, access, own_paw, other_paw):
    response = await term_api.get_abilities(_as(term_api, access, dict(paw=other_paw)))
    assert _body(response) == dict(abilities=[])


@pytest.mark.parametrize('access, own_paw, expected', [
    pytest.param(RED, 'paw-red', ['ability-app', 'ability-red'], id='red-caller'),
    pytest.param(BLUE, 'paw-blue', ['ability-app', 'ability-blue'], id='blue-caller'),
])
async def test_abilities_list_only_abilities_the_caller_matches(term_api, access, own_paw, expected):
    abilities = _body(await term_api.get_abilities(_as(term_api, access, dict(paw=own_paw))))['abilities']
    assert sorted(a['ability_id'] for a in abilities) == expected


async def test_unknown_paw_lists_no_history_or_abilities(term_api):
    assert _body(await term_api.get_history(_as(term_api, RED, dict(paw='paw-unknown')))) == []
    assert _body(await term_api.get_abilities(_as(term_api, RED, dict(paw='paw-unknown')))) == dict(abilities=[])
