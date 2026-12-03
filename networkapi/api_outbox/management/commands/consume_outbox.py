# -*- coding: utf-8 -*-
"""Consumes BGP events from Pub/Sub and applies them to the legacy tables (ADR-0003).

Roda continuamente por padrão. Use --once para processar um lote e sair, útil em cron.
"""
from optparse import make_option

from django.conf import settings
from django.core.management.base import BaseCommand

from networkapi.api_outbox.consumer import PubSubRestConsumer, consume_batch, run_forever
from networkapi.api_outbox.publisher import ServiceAccountTokenProvider


class Command(BaseCommand):
    help = 'Consumes BGP outbox events from Pub/Sub and applies them (ADR-0003).'
    option_list = BaseCommand.option_list + (
        make_option(
            '--once',
            action='store_true',
            default=False,
            help='Process one batch and exit.',
        ),
    )

    def handle(self, *args, **options):
        if not getattr(settings, 'OUTBOX_CONSUME_ENABLED', False):
            self.stdout.write('OUTBOX_CONSUME_ENABLED is off; nothing consumed.')
            return

        consumer = PubSubRestConsumer(
            project_id=settings.PUBSUB_PROJECT_ID,
            subscription=settings.PUBSUB_SUBSCRIPTION,
            token_provider=ServiceAccountTokenProvider(settings.PUBSUB_SA_KEY_FILE),
        )

        if options.get('once'):
            acked, received = consume_batch(consumer)
            self.stdout.write('received=%s acked=%s' % (received, acked))
            return

        run_forever(consumer)
