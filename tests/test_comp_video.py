from pytestqt import qtbot
from pytest import fixture
from avp.toolkit.ffmpeg import checkFfmpegVersion
from . import command, getTestDataPath, imageDataSum


@fixture
def coreWithVideoComp(qtbot, command):
    """Fixture providing a Command object with Video component added"""
    command.settings.setValue("outputHeight", 1080)
    command.settings.setValue("outputWidth", 1920)
    command.core.insertComponent(0, command.core.moduleIndexFor("Video"), command)
    yield command.core


def test_comp_video_set_path(qtbot, coreWithVideoComp):
    comp = coreWithVideoComp.selectedComponents[0]
    comp.videoPath = getTestDataPath("inputfiles/test.mp4")
    image = comp.previewRender()
    assert imageDataSum(image) == 670322899
