# SPDX-FileCopyrightText: 2026 Fil Houston
# SPDX-License-Identifier: GPL-3.0-or-later

"""Settings: typed schema, validation, atomic storage, export and import.

The catalogue is docs/settings.md. :class:`SettingsStore` loads and saves the
file on the settings partition (ADR 0008); :mod:`~track_id_printer.settings.transfer`
exports and imports it; :mod:`~track_id_printer.settings.convert` turns it into
the runtime objects of the selection rule and the receipt layout.
"""

from track_id_printer.settings.convert import (
    load_font_file,
    load_logo,
    to_cooldown_s,
    to_event_name,
    to_receipt_layout,
    to_selection_settings,
)
from track_id_printer.settings.migrations import MigrationError, migrate_document
from track_id_printer.settings.passwords import (
    generate_access_point_password,
    hash_password,
    verify_password,
)
from track_id_printer.settings.schema import (
    SCHEMA_VERSION,
    BehaviourSettings,
    BreathingSpeed,
    NetworkSettings,
    PrinterSettings,
    PrinterTransport,
    ReceiptProfile,
    ReceiptSettings,
    Settings,
    SettingsIssue,
    SettingsValidationError,
    SystemSettings,
    TracklistSettings,
    WifiNetwork,
    decode_settings,
    provision_first_start,
    settings_to_dict,
    validate_settings,
)
from track_id_printer.settings.storage import LoadResult, LoadStatus, SettingsStore
from track_id_printer.settings.transfer import (
    ExportResult,
    ImportResult,
    TransferError,
    commit_import,
    export_settings,
    import_json,
    import_settings,
)

__all__ = [
    "SCHEMA_VERSION",
    "BehaviourSettings",
    "BreathingSpeed",
    "ExportResult",
    "ImportResult",
    "LoadResult",
    "LoadStatus",
    "MigrationError",
    "NetworkSettings",
    "PrinterSettings",
    "PrinterTransport",
    "ReceiptProfile",
    "ReceiptSettings",
    "Settings",
    "SettingsIssue",
    "SettingsStore",
    "SettingsValidationError",
    "SystemSettings",
    "TracklistSettings",
    "TransferError",
    "WifiNetwork",
    "commit_import",
    "decode_settings",
    "export_settings",
    "generate_access_point_password",
    "hash_password",
    "import_json",
    "import_settings",
    "load_font_file",
    "load_logo",
    "migrate_document",
    "provision_first_start",
    "settings_to_dict",
    "to_cooldown_s",
    "to_event_name",
    "to_receipt_layout",
    "to_selection_settings",
    "validate_settings",
    "verify_password",
]
