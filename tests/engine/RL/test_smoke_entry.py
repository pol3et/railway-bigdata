from pathlib import Path


def test_docker_driver_and_overlay_exist():
    root=Path(__file__).parent
    assert (root/'smoke.py').is_file(), 'Docker smoke driver missing'
    assert (root/'compose.smoke.yaml').is_file(), 'Private runtime stack missing'
