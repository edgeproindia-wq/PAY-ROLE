"""Biometric sync speed and status: retries in the sync program, and the live status panel on the Biometric page."""
import datetime
import io
import json
import urllib.error
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .bio_agent import agent
from .bio_agent.agent import AgentError, http_request
from .biometric import sync_status
from .biometric_models import BiometricDevice, BiometricPunch
from .tests import make_company, make_user


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status, self._b = status, json.dumps(body or {'ok': True}).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class AgentRetryTests(TestCase):
    cfg = {'server_url': 'https://x.example.com', 'api_key': 'k', 'timeout_seconds': 5, 'retry_waits': [1, 2, 3]}

    def test_a_sleeping_website_is_tried_again_and_the_waits_are_used(self):
        calls = [urllib.error.URLError('timed out'), urllib.error.URLError('timed out'), FakeResp()]
        with mock.patch.object(agent.urllib.request, 'urlopen', side_effect=calls) as op, mock.patch.object(agent.time, 'sleep') as sl:
            status, body = http_request(self.cfg, 'GET', '/x')
        self.assertEqual((status, body['ok']), (200, True))
        self.assertEqual(op.call_count, 3)
        self.assertEqual([c.args[0] for c in sl.call_args_list], [1, 2])

    def test_it_gives_up_after_the_last_try_with_a_plain_error(self):
        with mock.patch.object(agent.urllib.request, 'urlopen', side_effect=urllib.error.URLError('down')) as op, mock.patch.object(agent.time, 'sleep'):
            with self.assertRaises(AgentError) as ctx:
                http_request(self.cfg, 'GET', '/x')
        self.assertEqual(op.call_count, 4)
        self.assertIn('Could not reach the website', str(ctx.exception))

    def test_a_server_error_is_retried_but_a_refused_key_is_not(self):
        err = urllib.error.HTTPError('u', 502, 'bad gateway', {}, io.BytesIO(b'{}'))
        with mock.patch.object(agent.urllib.request, 'urlopen', side_effect=[err, FakeResp()]) as op, mock.patch.object(agent.time, 'sleep'):
            self.assertEqual(http_request(self.cfg, 'GET', '/x')[0], 200)
        self.assertEqual(op.call_count, 2)
        bad = urllib.error.HTTPError('u', 401, 'no', {}, io.BytesIO(b'{}'))
        with mock.patch.object(agent.urllib.request, 'urlopen', side_effect=[bad]) as op, mock.patch.object(agent.time, 'sleep') as sl:
            self.assertEqual(http_request(self.cfg, 'GET', '/x')[0], 401)
        self.assertEqual((op.call_count, sl.call_count), (1, 0))

    def test_the_config_gets_retries_and_a_longer_website_timeout_by_default(self):
        import os, tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, 'config.json')
        with open(p, 'w') as fh:
            json.dump({'device_ip': '1.2.3.4', 'server_url': 'https://x.example.com', 'api_key': 'k'}, fh)
        cfg = agent.load_config(p)
        self.assertEqual(cfg['retry_waits'], [5, 15, 30])
        self.assertEqual(cfg['http_timeout'], 60)


class SyncStatusTests(TestCase):
    def setUp(self):
        self.co = make_company('Sync Co')
        self.other = make_company('Other Sync Co')
        self.owner = make_user('sync_owner', 'COMPANY_OWNER', self.co)
        self.now = timezone.now()

    def device(self, company, minutes_ago, name='HSR'):
        key = BiometricDevice.new_key()
        d = BiometricDevice.objects.create(company=company, name=name, key_hash=BiometricDevice.hash_key(key), key_prefix=key[:8],
                                           last_seen=self.now - datetime.timedelta(minutes=minutes_ago) if minutes_ago is not None else None)
        return d

    def punch(self, company, dev, uid, punched_ago_s, delay_s):
        p = BiometricPunch.objects.create(company=company, device=dev, device_user_id=uid, punched_at=self.now - datetime.timedelta(seconds=punched_ago_s))
        BiometricPunch.objects.filter(pk=p.pk).update(received_at=p.punched_at + datetime.timedelta(seconds=delay_s))
        return p

    def test_no_device_means_not_set_up(self):
        s = sync_status(self.co, self.now)
        self.assertEqual(s['state'], 'none')

    def test_a_recent_contact_is_ok_and_the_next_sync_time_is_shown(self):
        self.device(self.co, 0.5)
        s = sync_status(self.co, self.now)
        self.assertEqual(s['state'], 'ok')
        self.assertEqual(s['next_expected'], s['last_seen'] + datetime.timedelta(minutes=1))

    def test_silence_for_more_than_five_minutes_is_a_warning(self):
        self.device(self.co, 12)
        s = sync_status(self.co, self.now)
        self.assertEqual(s['state'], 'down')
        self.assertIn('minute', s['silent_for'])

    def test_the_delay_is_received_minus_punched_and_catch_up_is_counted_apart(self):
        dev = self.device(self.co, 0.2)
        self.punch(self.co, dev, '1', 600, 30)
        self.punch(self.co, dev, '2', 500, 90)
        self.punch(self.co, dev, '3', 40000, 30000)       # a punch that waited hours (PC was off): not part of the live average
        s = sync_status(self.co, self.now)
        self.assertEqual(s['live_count'], 2)
        self.assertEqual(s['catchup_count'], 1)
        self.assertEqual(s['avg_seconds'], 60)
        self.assertEqual(s['max_seconds'], 90)

    def test_another_company_is_never_counted(self):
        dev = self.device(self.co, 0.2)
        odev = self.device(self.other, 0.2, 'Other')
        self.punch(self.other, odev, '9', 300, 20)
        s = sync_status(self.co, self.now)
        self.assertEqual((s['live_count'], s['catchup_count']), (0, 0))
        self.assertIsNone(s['last_punch'])

    def test_the_biometric_page_shows_the_panel(self):
        self.device(self.co, 0.5)
        self.client.force_login(self.owner)
        r = self.client.get(reverse('bio_setup'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Sync status')
        self.assertContains(r, 'Next sync expected')
