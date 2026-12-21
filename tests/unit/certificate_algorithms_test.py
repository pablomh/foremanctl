import json
import os
import pathlib
import shutil
import subprocess
import sys

import obsah
import pytest
import yaml
from foremanctl import CERTIFICATE_ALGORITHMS
from foremanctl import update_certificate_algorithms

ROOT = pathlib.Path(__file__).resolve().parents[2]
METADATA = ROOT / 'src' / 'playbooks' / '_certificate_algorithm' / 'metadata.obsah.yaml'
DEFAULTS = ROOT / 'src' / 'roles' / 'certificates' / 'defaults' / 'main.yml'
RESOLVE_TASKS = ROOT / 'src' / 'roles' / 'certificates' / 'tasks' / 'resolve_algorithms.yml'
FILTER_PLUGINS = ROOT / 'src' / 'filter_plugins'
DEFAULT_ALGORITHMS = ['RSA', 'ML-DSA-87']
SERVER = 'test.example.com'

ADD = '--add-certificate-algorithm'
REMOVE = '--remove-certificate-algorithm'
RESET = '--reset-certificate-algorithms'
LEGACY = '--certificate-algorithms'


@pytest.mark.parametrize('current, additions, removals, expected', [
    (['RSA', 'ML-DSA-87'], [], [], ['RSA', 'ML-DSA-87']),
    (['RSA', 'ML-DSA-87'], ['ECC'], [], ['RSA', 'ML-DSA-87', 'ECC']),
    (['RSA', 'ML-DSA-87'], [], ['ML-DSA-87'], ['RSA']),
    (['RSA', 'ML-DSA-87'], [], ['RSA'], ['ML-DSA-87']),
    (['BOGUS'], [], [], None),
    (['RSA', 'ML-DSA-87'], ['ECC', 'ECC'], [], ['RSA', 'ML-DSA-87', 'ECC']),
    (['RSA', 'ML-DSA-87'], ['RSA'], [], ['RSA', 'ML-DSA-87']),
])
def test_update_certificate_algorithms(current, additions, removals, expected):
    if expected is None:
        with pytest.raises(ValueError, match='unsupported algorithms'):
            update_certificate_algorithms(current, additions, removals, CERTIFICATE_ALGORITHMS)
        return
    original = [list(values) for values in (current, additions, removals)]
    assert update_certificate_algorithms(
        current, additions, removals, CERTIFICATE_ALGORITHMS) == expected
    assert [current, additions, removals] == original


@pytest.mark.parametrize('current, additions, removals, message', [
    (['RSA'], [], ['RSA'], 'At least one certificate algorithm is required'),
    (['RSA'], ['ECC'], ['ECC'], 'Cannot add and remove the same certificate algorithm'),
    (['RSA'], 'ECC', [], 'must be a list of algorithm names'),
    (['RSA'], [], None, 'must be a list of algorithm names'),
])
def test_update_certificate_algorithms_rejects_invalid_changes(current, additions, removals, message):
    with pytest.raises(ValueError, match=message):
        update_certificate_algorithms(current, additions, removals, CERTIFICATE_ALGORITHMS)


def test_choices_are_consistent():
    metadata = yaml.safe_load(METADATA.read_text())
    defaults = yaml.safe_load(DEFAULTS.read_text())
    for name in ('certificates_algorithms_to_add', 'certificates_algorithms_to_remove'):
        assert tuple(metadata['variables'][name]['choices']) == CERTIFICATE_ALGORITHMS
    assert tuple(defaults['certificates_algorithm_choices']) == CERTIFICATE_ALGORITHMS


@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'src'))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'true')
    return tmp_path


def parse(cli, arguments):
    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args(['deploy'] + arguments)
    args = obsah.reset_args(obsah.ApplicationConfig, args.playbook.metadata, args)
    extra_vars = json.loads(obsah.generate_ansible_args('inventory', args, parser.obsah_arguments)[-1])
    return parser, args, extra_vars


def test_cli_collects_repeatable_operations(cli):
    _, args, extra_vars = parse(cli, [ADD, 'ECC', ADD, 'RSA', ADD, 'ECC', REMOVE, 'ML-DSA-87'])
    assert args.certificates_algorithms_to_add == ['ECC', 'RSA']
    assert args.certificates_algorithms_to_remove == ['ML-DSA-87']
    assert extra_vars['certificates_algorithms_to_add'] == ['ECC', 'RSA']
    assert extra_vars['certificates_algorithms_to_remove'] == ['ML-DSA-87']


@pytest.mark.parametrize('changes', [[], [ADD, 'ECC', REMOVE, 'RSA']])
def test_cli_accepts_explicit_reset(cli, changes):
    _, args, extra_vars = parse(cli, [RESET] + changes)
    assert args.certificates_algorithms_reset is True
    assert extra_vars['certificates_algorithms_reset'] is True
    if changes:
        assert extra_vars['certificates_algorithms_to_add'] == ['ECC']
        assert extra_vars['certificates_algorithms_to_remove'] == ['RSA']


@pytest.mark.parametrize('flag', [ADD, REMOVE])
@pytest.mark.parametrize('value', ['', 'RSA,ECC', 'unknown', 'rsa'])
def test_cli_rejects_invalid_algorithms(cli, flag, value):
    parser = obsah.obsah_argument_parser(targets=[])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(['deploy', flag, value])
    assert exc.value.code == 2


def test_cli_no_longer_accepts_the_whole_list_option(cli):
    parser = obsah.obsah_argument_parser(targets=[])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(['deploy', LEGACY, 'RSA,ML-DSA-87'])
    assert exc.value.code == 2


@pytest.mark.parametrize('command', [[], [ADD, 'ECC', REMOVE, 'ML-DSA-87', RESET]])
def test_cli_operations_are_not_persisted(cli, command):
    parser, args, _ = parse(cli, command)
    obsah.persist_args(obsah.ApplicationConfig, args, parser.obsah_dont_persist)
    persisted = yaml.safe_load((cli / 'parameters.yaml').read_text(encoding='utf-8')) or {}
    for key in ('certificates_algorithms_to_add',
                'certificates_algorithms_to_remove',
                'certificates_algorithms_reset'):
        assert key not in persisted

    _, _, extra_vars = parse(cli, [])
    assert not any(key.startswith('certificates_algorithms') for key in extra_vars)


def test_cli_ignores_a_legacy_persisted_list(cli):
    (cli / 'parameters.yaml').write_text(
        yaml.safe_dump({'certificates_algorithms': ['RSA']}), encoding='utf-8')
    _, _, extra_vars = parse(cli, [])
    assert 'certificates_algorithms' not in extra_vars
    assert not any(key.startswith('certificates_algorithms') for key in extra_vars)


RESOLVE_PLAYBOOK = """
- hosts: localhost
  gather_facts: false
  connection: local
  tasks:
    - name: Load role defaults
      ansible.builtin.include_vars:
        file: "{defaults}"
    - name: Resolve the enabled algorithm order
      ansible.builtin.include_tasks: "{resolve}"
    - name: Write the resolved values
      ansible.builtin.copy:
        content: "{{{{ {{'enabled': certificates_enabled_algorithms,
                         'primary': certificates_primary_algorithm,
                         'client': certificates_client_algorithm_type,
                         'changed': _certificates_primary_changed}} | to_json }}}}"
        dest: "{output}"
        mode: '0644'
"""


def run_playbook(tmp_path, playbook, extra):
    ansible_playbook = shutil.which('ansible-playbook')
    if ansible_playbook is None:
        pytest.skip('ansible-playbook is not available')

    path = tmp_path / 'playbook.yml'
    path.write_text(playbook)
    extra = dict(extra, ansible_python_interpreter=sys.executable)
    environment = dict(os.environ)
    environment['ANSIBLE_FILTER_PLUGINS'] = str(FILTER_PLUGINS)
    command = [ansible_playbook, '-i', 'localhost,', str(path), '-e', json.dumps(extra)]
    return subprocess.run(command, text=True, capture_output=True, env=environment)


def resolve(tmp_path, ca_dir=None, **extra):
    ca_dir = ca_dir or (tmp_path / 'certs')
    ca_dir.mkdir(parents=True, exist_ok=True)
    output = tmp_path / 'resolved.json'
    result = run_playbook(tmp_path, RESOLVE_PLAYBOOK.format(
        defaults=DEFAULTS, resolve=RESOLVE_TASKS, output=output), {
            'certificates_ca_directory': str(ca_dir),
            'certificates_ca_directory_certs': str(ca_dir / 'certs'),
            'certificates_hostname': SERVER,
            **extra,
        })
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(output.read_text())


def write_record(ca_dir, algorithms, client=None):
    ca_dir.mkdir(parents=True, exist_ok=True)
    record = {'certificates_enabled_algorithms': algorithms}
    if client is not None:
        record['certificates_client_algorithm_type'] = client
    (ca_dir / 'algorithms.yaml').write_text(yaml.safe_dump(record))


def make_ecc_certificate(ca_dir):
    openssl = shutil.which('openssl')
    if openssl is None:
        pytest.skip('openssl is not available')
    certs = ca_dir / 'certs'
    certs.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [openssl, 'req', '-x509', '-newkey', 'ec',
         '-pkeyopt', 'ec_paramgen_curve:secp384r1', '-nodes',
         '-subj', f'/CN={SERVER}', '-keyout', str(certs / f'{SERVER}.key'),
         '-out', str(certs / f'{SERVER}.crt'), '-days', '1'],
        text=True, capture_output=True)
    if result.returncode != 0:
        pytest.skip(f'openssl cannot generate ECC keys: {result.stderr.strip()}')


def test_fresh_install_uses_the_defaults(tmp_path):
    resolved = resolve(tmp_path)
    assert resolved['enabled'] == DEFAULT_ALGORITHMS
    assert resolved['primary'] == 'RSA'
    assert resolved['client'] == 'RSA'
    assert resolved['changed'] is False


def test_recorded_order_is_adopted(tmp_path):
    ca_dir = tmp_path / 'certs'
    write_record(ca_dir, ['ML-DSA-87', 'RSA'], client='ML-DSA-87')
    resolved = resolve(tmp_path, ca_dir)
    assert resolved['enabled'] == ['ML-DSA-87', 'RSA']
    assert resolved['primary'] == 'ML-DSA-87'
    assert resolved['client'] == 'ML-DSA-87'
    assert resolved['changed'] is False


def test_removing_the_primary_algorithm_is_detected(tmp_path):
    ca_dir = tmp_path / 'certs'
    write_record(ca_dir, DEFAULT_ALGORITHMS)
    resolved = resolve(tmp_path, ca_dir, certificates_algorithms_to_remove=['RSA'])
    assert resolved['enabled'] == ['ML-DSA-87']
    assert resolved['primary'] == 'ML-DSA-87'
    assert resolved['changed'] is True


def test_adding_an_algorithm_keeps_the_primary(tmp_path):
    ca_dir = tmp_path / 'certs'
    write_record(ca_dir, ['ML-DSA-87'])
    resolved = resolve(tmp_path, ca_dir, certificates_algorithms_to_add=['RSA'])
    assert resolved['enabled'] == ['ML-DSA-87', 'RSA']
    assert resolved['primary'] == 'ML-DSA-87'
    assert resolved['changed'] is False


def test_reset_restores_the_defaults(tmp_path):
    ca_dir = tmp_path / 'certs'
    write_record(ca_dir, ['ML-DSA-87'])
    # Reset ignores the record, so the previously deployed primary comes from the existing CA.
    (ca_dir / 'certs').mkdir()
    (ca_dir / 'certs' / 'mldsa-87-ca.crt').write_text('placeholder')
    resolved = resolve(tmp_path, ca_dir, certificates_algorithms_reset=True)
    assert resolved['enabled'] == DEFAULT_ALGORITHMS
    assert resolved['primary'] == 'RSA'
    assert resolved['changed'] is True


def test_single_scheme_install_is_detected_from_the_typed_ca(tmp_path):
    ca_dir = tmp_path / 'certs'
    (ca_dir / 'certs').mkdir(parents=True)
    (ca_dir / 'certs' / 'rsa-ca.crt').write_text('placeholder')
    assert resolve(tmp_path, ca_dir)['enabled'] == ['RSA']


def test_multi_scheme_install_without_a_record_uses_the_flat_certificate(tmp_path):
    ca_dir = tmp_path / 'certs'
    (ca_dir / 'certs').mkdir(parents=True)
    for name in ('rsa-ca.crt', 'ecc-ca.crt'):
        (ca_dir / 'certs' / name).write_text('placeholder')
    make_ecc_certificate(ca_dir)
    resolved = resolve(tmp_path, ca_dir)
    assert resolved['enabled'] == ['ECC', 'RSA']
    assert resolved['primary'] == 'ECC'


def test_conflicting_operations_are_rejected(tmp_path):
    ca_dir = tmp_path / 'certs'
    write_record(ca_dir, DEFAULT_ALGORITHMS)
    output = tmp_path / 'resolved.json'
    result = run_playbook(tmp_path, RESOLVE_PLAYBOOK.format(
        defaults=DEFAULTS, resolve=RESOLVE_TASKS, output=output), {
            'certificates_ca_directory': str(ca_dir),
            'certificates_ca_directory_certs': str(ca_dir / 'certs'),
            'certificates_hostname': SERVER,
            'certificates_algorithms_to_add': ['ECC'],
            'certificates_algorithms_to_remove': ['ECC'],
        })
    assert result.returncode != 0
    assert 'Cannot add and remove the same certificate algorithm' in result.stdout + result.stderr


@pytest.mark.parametrize('record', [
    {'certificates_enabled_algorithms': []},
    {'certificates_enabled_algorithms': ['BOGUS']},
    {'certificates_enabled_algorithms': 'RSA'},
    ['RSA'],
])
def test_invalid_records_are_rejected(tmp_path, record):
    ca_dir = tmp_path / 'certs'
    ca_dir.mkdir()
    (ca_dir / 'algorithms.yaml').write_text(yaml.safe_dump(record))
    output = tmp_path / 'resolved.json'
    result = run_playbook(tmp_path, RESOLVE_PLAYBOOK.format(
        defaults=DEFAULTS, resolve=RESOLVE_TASKS, output=output), {
            'certificates_ca_directory': str(ca_dir),
            'certificates_ca_directory_certs': str(ca_dir / 'certs'),
            'certificates_hostname': SERVER,
        })
    assert result.returncode != 0
    assert 'Invalid certificate algorithm record' in result.stdout + result.stderr


@pytest.mark.parametrize('record', [
    'not: [valid\n',
    yaml.safe_dump({'certificates_enabled_algorithms': []}),
    yaml.safe_dump({'certificates_enabled_algorithms': ['BOGUS']}),
])
def test_reset_recovers_from_an_invalid_record(tmp_path, record):
    ca_dir = tmp_path / 'certs'
    ca_dir.mkdir()
    (ca_dir / 'algorithms.yaml').write_text(record)
    resolved = resolve(tmp_path, ca_dir, certificates_algorithms_reset=True)
    assert resolved['enabled'] == DEFAULT_ALGORITHMS
    assert resolved['primary'] == 'RSA'
    assert resolved['changed'] is False


def test_malformed_record_still_fails_without_reset(tmp_path):
    ca_dir = tmp_path / 'certs'
    ca_dir.mkdir()
    (ca_dir / 'algorithms.yaml').write_text('not: [valid\n')
    output = tmp_path / 'resolved.json'
    result = run_playbook(tmp_path, RESOLVE_PLAYBOOK.format(
        defaults=DEFAULTS, resolve=RESOLVE_TASKS, output=output), {
            'certificates_ca_directory': str(ca_dir),
            'certificates_ca_directory_certs': str(ca_dir / 'certs'),
            'certificates_hostname': SERVER,
        })
    assert result.returncode != 0
