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
                   if task.get('name') == 'Restart the image services whose image changed')
    assert restart['loop'] == '{{ images_units_to_restart }}'
    assert '00-pull-always.conf' not in yaml.safe_dump(load_tasks())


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


def test_pull_images_fails_on_pull_failure():
    names = ordered_names()
    assert names.index('Fail when any image could not be pulled') < names.index('Restart the image services whose image changed')
    fail = next(task for task in load_tasks() if task['name'] == 'Fail when any image could not be pulled')
    assert fail['ansible.builtin.assert']['that'] == '_images_failed | length == 0'
    assert "No service was restarted" in fail['ansible.builtin.assert']['fail_msg']


def test_pull_images_reloads_systemd_before_resolving_references():
    names = ordered_names()
    reload_task = next(task for task in load_tasks()
                       if task['name'] == 'Reload systemd after removing stale pull overrides')
    assert 'when' not in reload_task
    assert names.index('Reload systemd after removing stale pull overrides') < \
        names.index('Block image pulling in air-gapped mode') < \
        names.index('Query the deployed image units')


def test_pull_images_skips_never_policy_images():
    resolve = next(task for task in load_tasks()
                   if task['name'] == 'Resolve the effective image reference per deployed image unit')
    assert "_match[0] != 'never'" in resolve['when']


def test_pull_images_restarts_only_changed_units():
    names = ordered_names()
    assert names.index('Compute the image units to restart, in deployment order') < \
        names.index('Restart the image services whose image changed')
    compute = next(task for task in load_tasks()
                   if task['name'] == 'Compute the image units to restart, in deployment order')
    assert "selectattr('changed')" in compute['vars']['_images_changed']


def test_pull_images_pulls_with_force_and_always_policy():
    tasks = load_tasks()
    pull = next(task for task in tasks if task['name'] == 'Pull the deployed images')
    module = pull['containers.podman.podman_image']
    assert module['state'] == 'present'
    assert module['force'] is True
    assert module['auth_file'] == '{{ images_registry_auth_file }}'
    assert 'always' in module['pull_extra_args']
    assert '--retry' in module['pull_extra_args']
