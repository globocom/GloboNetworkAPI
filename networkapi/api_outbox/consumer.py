# -*- coding: utf-8 -*-
"""Pull consumer for events coming from the BGP service (ADR-0003).

Usa a API REST do Pub/Sub, pelo mesmo motivo do publisher: Python 2.7.

Regras:
- Cada evento é aplicado em uma transação. Aplicado, duplicado ou antigo: ack.
- ``DependencyPending`` ou erro: sem ack, para o Pub/Sub reentregar. A dead-letter
  da assinatura cuida dos casos que não se resolvem.
- O lote para no primeiro evento que precisa de nova tentativa. Assim, os eventos
  seguintes da mesma linha não passam na frente (ordering key).
"""
import base64
import json
import logging
import time

import requests

from django.db import transaction

from networkapi.api_outbox.inbound import DependencyPending, apply_event
from networkapi.api_outbox.publisher import PUBSUB_BASE_URL, REQUEST_TIMEOUT

log = logging.getLogger(__name__)

ACK = 'ack'
RETRY = 'retry'


class ConsumeError(Exception):
    pass


class PubSubRestConsumer(object):
    """Pull and acknowledge messages from one subscription."""

    def __init__(self, project_id, subscription, token_provider, max_messages=10):
        self._url = '%s/projects/%s/subscriptions/%s' % (PUBSUB_BASE_URL, project_id, subscription)
        self._tokens = token_provider
        self._max_messages = max_messages

    def _post(self, action, body):
        response = requests.post(
            '%s:%s' % (self._url, action),
            data=json.dumps(body),
            headers={
                'Authorization': 'Bearer %s' % self._tokens.get(),
                'Content-Type': 'application/json',
            },
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code != 200:
            raise ConsumeError('Pub/Sub returned %s: %s' % (response.status_code, response.text[:500]))
        return response.json()

    def pull(self):
        """Returns a list of (ack_id, envelope) tuples."""
        body = self._post('pull', {'maxMessages': self._max_messages})
        messages = []
        for received in body.get('receivedMessages', []):
            data = base64.b64decode(received['message']['data']).decode('utf-8')
            messages.append((received['ackId'], json.loads(data)))
        return messages

    def acknowledge(self, ack_ids):
        if ack_ids:
            self._post('acknowledge', {'ackIds': ack_ids})


def handle_envelope(envelope):
    """Apply one envelope in its own transaction. Returns ACK or RETRY."""
    try:
        with transaction.commit_on_success():
            apply_event(envelope)
        return ACK
    except DependencyPending as exc:
        log.warning('Inbound event waiting for dependency: %s', exc)
        return RETRY
    except Exception:
        log.exception('Inbound event failed; it will be redelivered')
        return RETRY


def consume_batch(consumer, handle=handle_envelope):
    """Process one pull. Returns (acked, received)."""
    messages = consumer.pull()
    acked = []
    for ack_id, envelope in messages:
        if handle(envelope) == ACK:
            acked.append(ack_id)
        else:
            break
    consumer.acknowledge(acked)
    return len(acked), len(messages)


def run_forever(consumer, idle_seconds=5, handle=handle_envelope):
    while True:
        acked, received = consume_batch(consumer, handle)
        if received == 0:
            time.sleep(idle_seconds)
