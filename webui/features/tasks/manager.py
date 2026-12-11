"""Small, deterministic presentation rules for the task manager."""


def task_page(tasks, requested_page=0, page_size=12):
    """Return a bounded page, clamping the index after deletion or filtering."""
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    count = max(1, (len(tasks) + page_size - 1) // page_size)
    index = max(0, min(int(requested_page), count - 1))
    return tasks[index * page_size:(index + 1) * page_size], index, count
