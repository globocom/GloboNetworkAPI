# -*- coding: utf-8 -*-
"""Conversão entre o payload do outbox e as colunas de cada tabela (ADR-0003).

Espelha networkapi-bgp src/outbox/serializers.py. As duas tabelas de campos
precisam ficar iguais; mudar uma exige mudar a outra.

- ``payload_from_row``: linha do legado -> payload (saída).
- ``row_for_legacy``: payload vindo do BGP -> colunas do legado (entrada).

Campos só do BGP (``type``, ``description``) não existem no legado e são
descartados. Campos só do legado (senha, timers) recebem o valor padrão de
``LEGACY_ONLY_DEFAULTS`` ao serem gravados.

Pendência: a resolução de IDs (equipamento, ambiente, IP) assume que os dois
lados usam os mesmos IDs. Ver docs/contratos/payload-outbox-bgp-legado.md.
"""

TABLE_FIELDS = {
    'asn': ['id', 'name', 'description'],
    'asn_equipment': ['id', 'id_asn', 'id_equipment'],
    'route_map': ['id', 'name'],
    'route_map_entry': ['id', 'action', 'action_reconfig', 'order', 'id_list_config_bgp', 'id_route_map'],
    'equipment_route_map': ['id', 'id_equipment', 'id_route_map'],
    'peer_group': ['id', 'name', 'id_route_map_in', 'id_route_map_out'],
    'environment_peer_group': ['id', 'id_environment', 'id_peer_group'],
    'neighbor_v4': [
        'id', 'description', 'id_local_asn', 'id_remote_asn', 'id_local_ip', 'id_remote_ip',
        'id_peer_group', 'remove_private_as', 'kind', 'community', 'next_hop_self',
        'soft_reconfiguration', 'created',
    ],
}

# Colunas que só o BGP tem. Entram no payload; ao gravar no legado, são descartadas.
BGP_ONLY_FIELDS = {
    'asn': ['type'],
    'route_map': ['description'],
    'peer_group': ['description'],
}

# Colunas que só o legado tem. Ao gravar no legado, recebem o padrão abaixo.
LEGACY_ONLY_DEFAULTS = {
    'neighbor_v4': {
        'virtual_interface': '',
        'password': '',
        'maximum_hops': '',
        'timer_keepalive': '',
        'timer_timeout': '',
    },
}


def payload_from_row(table, row):
    """Monta o payload do evento a partir de uma linha do legado (dict coluna -> valor)."""
    fields = TABLE_FIELDS[table] + BGP_ONLY_FIELDS.get(table, [])
    return dict((field, row.get(field)) for field in fields)


def row_for_legacy(table, payload):
    """Converte um payload vindo do BGP para as colunas do legado."""
    row = dict((field, payload[field]) for field in TABLE_FIELDS[table] if field in payload)
    for field, default in LEGACY_ONLY_DEFAULTS.get(table, {}).items():
        row.setdefault(field, default)
    return row
