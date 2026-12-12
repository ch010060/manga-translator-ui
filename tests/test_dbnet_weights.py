from unittest.mock import patch

import pytest
import torch
from torchvision.models import ResNet34_Weights, ResNet101_Weights

from manga_translator.detection.default_utils import DBNet_resnet34, DBNet_resnet101


@pytest.mark.parametrize('module, builder, weights', [
    (DBNet_resnet34, 'resnet34', ResNet34_Weights.IMAGENET1K_V1),
    (DBNet_resnet101, 'resnet101', ResNet101_Weights.IMAGENET1K_V1),
])
def test_dbnet_backbone_weights(module, builder, weights):
    # Check the legacy True mapping without downloading ImageNet weights.
    with torch.device('meta'), patch.object(module, builder) as build:
        module.TextDetection()
        build.assert_called_once_with(weights=None)
        build.reset_mock()
        module.TextDetection(pretrained=False)
        build.assert_called_once_with(weights=None)
        build.reset_mock()
        module.TextDetection(pretrained=True)
        build.assert_called_once_with(weights=weights)
