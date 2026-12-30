"""Helpers for the Appwrite checks performed during initial setup."""


def check_child_devices(assignments, project_url, cancel_event,
                        check_device_exists, merged_device_ids=None):
    """Check remote child-device names, returning cancelled, duplicates, or ok.

    Network errors intentionally propagate so the UI can offer a retry rather
    than proceeding with an incomplete database check. Previously confirmed
    merges are skipped while the remaining child devices are still checked.
    """
    merged = {str(device_id).strip().lower()
              for device_id in (merged_device_ids or ())}
    checked = set()
    duplicates = []
    # assignments: (sid, role, username, device_id[, child_id])
    for _sid, role, _username, device_id, *child in assignments:
        if cancel_event.is_set():
            return "cancelled", None
        if role != "child":
            continue
        # Przypisanie urządzenia do ISTNIEJĄCEGO dziecka (child_id podane)
        # nie tworzy nowego wiersza w bazie, więc powtarzająca się nazwa
        # urządzenia nie jest konfliktem i nie może pokazywać okna
        # „połączyć profile?”.
        if any(str(c or "").strip() for c in child):
            continue
        normalized_id = device_id.strip().lower()
        if normalized_id in merged or normalized_id in checked:
            continue
        checked.add(normalized_id)
        exists = check_device_exists(project_url, device_id)
        if cancel_event.is_set():
            return "cancelled", None
        if exists:
            duplicates.append(device_id)
    if duplicates:
        return "duplicates", duplicates
    return ("cancelled", None) if cancel_event.is_set() else ("ok", None)
