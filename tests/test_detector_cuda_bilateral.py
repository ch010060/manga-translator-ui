from unittest.mock import Mock, patch
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from manga_translator.detection.default import DefaultDetector


def detector(device='cuda'):
    instance = object.__new__(DefaultDetector)
    instance.device = device
    instance._opencv_cuda_bilateral = None
    instance.logger = Mock()
    return instance


@pytest.mark.parametrize('device', ['cpu', 'mps'])
def test_cpu_devices_never_probe_cuda(device):
    image = np.full((24, 32, 3), 128, np.uint8)
    with patch.object(cv2.cuda, 'getCudaEnabledDeviceCount') as probe:
        np.testing.assert_array_equal(detector(device)._bilateral_filter(image),
                                      cv2.bilateralFilter(image, 17, 80, 80))
    probe.assert_not_called()


def test_cpu_only_opencv_falls_back_and_caches_capability():
    image = np.full((24, 32, 3), 128, np.uint8)
    instance = detector()
    with patch.object(cv2.cuda, 'bilateralFilter', Mock(), create=True), \
            patch.object(cv2.cuda, 'getCudaEnabledDeviceCount', return_value=0) as probe:
        for _ in range(2):
            np.testing.assert_array_equal(instance._bilateral_filter(image), image)
    assert probe.call_count == 1


def test_missing_cuda_filter_keeps_cpu_path():
    image = np.full((24, 32, 3), 128, np.uint8)
    with patch.object(cv2, 'cuda', SimpleNamespace()):
        np.testing.assert_array_equal(detector()._bilateral_filter(image), image)


@pytest.mark.parametrize('device,index', [('cuda', 1), ('cuda:0', 0)])
def test_cuda_upload_filter_download_on_model_device(device, index):
    image = np.full((24, 32, 3), 128, np.uint8)
    mat, result = Mock(), Mock()
    result.download.return_value = image.copy()
    gpu_filter = Mock(return_value=result)
    with patch.object(cv2.cuda, 'bilateralFilter', gpu_filter, create=True), \
            patch.object(cv2.cuda, 'getCudaEnabledDeviceCount', return_value=2), \
            patch.object(cv2.cuda, 'setDevice') as select, \
            patch('torch.cuda.current_device', return_value=1), \
            patch.object(cv2, 'cuda_GpuMat', return_value=mat):
        np.testing.assert_array_equal(detector(device)._bilateral_filter(image), image)
    select.assert_called_once_with(index)
    mat.upload.assert_called_once_with(image)
    gpu_filter.assert_called_once_with(mat, 17, 80, 80)
    result.download.assert_called_once_with()


def test_cuda_error_falls_back_and_disables_repeated_attempts():
    image = np.full((24, 32, 3), 128, np.uint8)
    instance = detector()
    gpu_filter = Mock(side_effect=cv2.error('CUDA out of memory'))
    with patch.object(cv2.cuda, 'bilateralFilter', gpu_filter, create=True), \
            patch.object(cv2.cuda, 'getCudaEnabledDeviceCount', return_value=1), \
            patch.object(cv2.cuda, 'setDevice'), \
            patch('torch.cuda.current_device', return_value=0), \
            patch.object(cv2, 'cuda_GpuMat'):
        for _ in range(2):
            np.testing.assert_array_equal(instance._bilateral_filter(image), image)
    assert gpu_filter.call_count == 1
    assert instance._opencv_cuda_bilateral is False
    instance.logger.warning.assert_called_once()


def test_float_image_keeps_cpu_filter():
    image = np.full((24, 32, 3), 0.5, np.float32)
    with patch.object(cv2.cuda, 'getCudaEnabledDeviceCount') as probe:
        np.testing.assert_array_equal(detector()._bilateral_filter(image),
                                      cv2.bilateralFilter(image, 17, 80, 80))
    probe.assert_not_called()
