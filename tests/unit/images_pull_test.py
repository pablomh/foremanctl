import os

import yaml

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', '..', 'src'))
ROLES_DIR = os.path.join(SRC_DIR, 'roles')


def load_tasks():
    with open(os.path.join(ROLES_DIR, 'images', 'tasks', 'pull.yaml'), 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def all_tasks(tasks=None):
    tasks = load_tasks() if tasks is None else tasks
    for task in tasks:
        yield task
        for child in task.get('block', []) + task.get('always', []):
            yield from all_tasks([child])


def ordered_names():
    return [task.get('name') for task in all_tasks()]


def test_pull_images_skips_unchanged_images():
    restart = next(task for task in all_tasks()
                   if task.get('name') == 'Pull images serially via image services')
    assert restart['loop'] == '{{ images_units_to_restart }}'
    dump = yaml.safe_dump(load_tasks())
    assert '00-pull-always.conf' in dump
    block = next(task for task in load_tasks() if task.get('name') == 'Pull images')
    assert block['when'] == 'images_units_to_restart | length > 0'
    for task in all_tasks():
        for key in ('ansible.builtin.copy', 'ansible.builtin.file'):
            if key in task and '00-pull-always.conf' in yaml.safe_dump(task):
                assert task['loop'] == '{{ images_units_to_restart }}'


def test_pull_images_is_module_only_no_shell():
    for task in all_tasks():
        if 'block' in task or 'always' in task:
            continue
        action = next((key for key in task if key.startswith(('ansible.builtin.', 'containers.podman.', 'community.general.'))), None)
        assert action is not None, task
        assert action not in ('ansible.builtin.shell', 'ansible.builtin.command'), task


def test_pull_images_fails_fast_in_air_gapped():
    fail_task = next(task for task in load_tasks() if task['name'] == 'Block image pulling in air-gapped mode')
    assert fail_task['when'] == 'images_air_gapped'


def test_pull_images_fails_on_registry_pull_failure():
    names = ordered_names()
    assert names.index('Fail when any registry image could not be pulled') < names.index('Pull images serially via image services')
    fail = next(task for task in load_tasks() if task['name'] == 'Fail when any registry image could not be pulled')
    assert fail['ansible.builtin.assert']['that'] == '_images_failed_registry | length == 0'
    assert "No service was restarted" in fail['ansible.builtin.assert']['fail_msg']


def test_pull_images_reloads_systemd_only_in_air_gapped():
    reload_task = next(task for task in load_tasks()
                       if task['name'] == 'Reload systemd after removing stale pull overrides')
    assert reload_task['when'] == 'images_air_gapped'


def test_pull_images_restarts_only_changed_units():
    tasks = load_tasks()
    names = ordered_names()
    assert names.index('Compute the image units to restart, in deployment order') < \
        names.index('Pull images serially via image services')
    classify = next(task for task in tasks
                    if task['name'] == 'Compute which image units need their service restarted')
    classification = yaml.safe_dump(classify)
    assert "_images_changed" in classification
    assert "_images_local" in classification
    assert "_images_missing" in classification


def test_pull_images_pulls_with_force_and_always_policy():
    tasks = load_tasks()
    pull = next(task for task in tasks if task['name'] == 'Pull the deployed images')
    module = pull['containers.podman.podman_image']
    assert module['state'] == 'present'
    assert module['force'] is True
    assert module['auth_file'] == '{{ images_registry_auth_file }}'
    assert 'always' in module['pull_extra_args']
    assert '--retry' in module['pull_extra_args']
