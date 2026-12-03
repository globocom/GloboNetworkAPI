# -*- coding: utf-8 -*-
"""Applies inbound outbox events from the BGP service to the legacy tables (ADR-0003).

Espelha networkapi-bgp src/outbox/inbound.py. Para cada evento:

1. Ignora se o ``event_id`` já foi aplicado.
2. Traduz o id da linha e as FKs que apontam para tabelas replicadas, usando
   ``ReplicaIdMap``. IDs externos (equipamento, ambiente, IP) são mantidos.
3. Ignora se a linha local já tem ``version`` maior ou igual à recebida.
4. Grava a linha com a ``version`` recebida dentro de ``suppressed_capture``, para
   não gerar evento de volta para o BGP (prevenção de loop).

Quem chama controla a transação: use ``transaction.atomic`` por evento.
"""
from datetime import datetime

from networkapi.api_asn.models import Asn, AsnEquipment
from networkapi.api_neighbor.models import NeighborV4
from networkapi.api_outbox.capture import suppressed_capture
from networkapi.api_outbox.models import InboundEvent, ReplicaIdMap
from networkapi.api_outbox.serializers import row_for_legacy
from networkapi.api_peer_group.models import EnvironmentPeerGroup, PeerGroup
from networkapi.api_route_map.models import EquipmentRouteMap, RouteMap, RouteMapEntry

MODELS = {
    'asn': Asn,
    'asn_equipment': AsnEquipment,
    'route_map': RouteMap,
    'route_map_entry': RouteMapEntry,
    'equipment_route_map': EquipmentRouteMap,
    'peer_group': PeerGroup,
    'environment_peer_group': EnvironmentPeerGroup,
    'neighbor_v4': NeighborV4,
}

# FKs para tabelas replicadas. Os valores são ids locais, traduzidos por ReplicaIdMap.
# As demais FKs (id_equipment, id_environment, id_local_ip, id_remote_ip,
# id_list_config_bgp) são externas e mantidas.
REPLICA_FKS = {
    'asn_equipment': {'id_asn': 'asn'},
    'route_map_entry': {'id_route_map': 'route_map'},
    'equipment_route_map': {'id_route_map': 'route_map'},
    'peer_group': {'id_route_map_in': 'route_map', 'id_route_map_out': 'route_map'},
    'environment_peer_group': {'id_peer_group': 'peer_group'},
    'neighbor_v4': {'id_local_asn': 'asn', 'id_remote_asn': 'asn', 'id_peer_group': 'peer_group'},
}

RESULT_APPLIED = 'applied'
RESULT_DUPLICATE = 'duplicate'
RESULT_STALE = 'stale'


class DependencyPending(Exception):
    """A referenced replicated row has not arrived yet. The event should be retried later."""


def _local_id(aggregate, remote_id):
    try:
        return ReplicaIdMap.objects.get(aggregate=aggregate, remote_id=remote_id).local_id
    except ReplicaIdMap.DoesNotExist:
        return None


def _current(model, local_id):
    if local_id is None:
        return None
    try:
        return model.objects.get(pk=local_id)
    except model.DoesNotExist:
        return None


def _translate_fks(table, values):
    for field, target in REPLICA_FKS.get(table, {}).items():
        value = values.get(field)
        if value is None:
            continue
        local = _local_id(target, value)
        if local is None:
            raise DependencyPending('%s %s not replicated yet' % (target, value))
        values[field] = local
    return values


def _attnames(model, row):
    """Converte nomes de coluna (id_asn) para atributos do Django (asn_id)."""
    by_column = dict((field.column, field.attname) for field in model._meta.fields)
    return dict((by_column[column], value) for column, value in row.items() if column in by_column)


def _not_null_text(model, attrs):
    """O legado grava texto NOT NULL. Um None vindo do BGP vira string vazia."""
    for field in model._meta.fields:
        if field.attname not in attrs or attrs[field.attname] is not None or field.null:
            continue
        if field.get_internal_type() in ('CharField', 'TextField'):
            attrs[field.attname] = ''
    return attrs


def apply_event(envelope):
    """Aplica um envelope vindo do BGP. Retorna applied, duplicate ou stale."""
    event_id = envelope['event_id']
    if InboundEvent.objects.filter(event_id=event_id).exists():
        return RESULT_DUPLICATE

    table = envelope['aggregate']
    model = MODELS[table]
    remote_id = int(envelope['aggregate_id'])
    version = int(envelope['version'])
    local_id = _local_id(table, remote_id)

    with suppressed_capture():
        current = _current(model, local_id)

        if envelope['op'] == 'delete':
            if current is not None:
                current.delete()
            ReplicaIdMap.objects.filter(aggregate=table, remote_id=remote_id).delete()
            result = RESULT_APPLIED
        elif current is not None and (current.version or 0) >= version:
            result = RESULT_STALE
        else:
            values = _translate_fks(table, row_for_legacy(table, envelope['payload']))
            values.pop('id', None)
            attrs = _not_null_text(model, _attnames(model, values))
            if current is None:
                current = model(**attrs)
            else:
                for field, value in attrs.items():
                    setattr(current, field, value)
            current.version = version
            current.save()
            if local_id is None:
                ReplicaIdMap.objects.create(aggregate=table, remote_id=remote_id, local_id=current.pk)
            result = RESULT_APPLIED

    InboundEvent.objects.create(event_id=event_id, processed_at=datetime.utcnow())
    return result
