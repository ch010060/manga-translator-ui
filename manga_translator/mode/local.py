#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
命令行翻译工具 - 直接使用 UI 层的翻译逻辑
支持子进程模式进行内存管理和断点续传
"""
import argparse
import asyncio
import multiprocessing
import os
import queue
import sys
import threading
from pathlib import Path

# 添加项目根目录到 Python 路径
ROOT_DIR = Path(__file__).parent.parent.parent  # 上两级目录
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / 'desktop_qt_ui'))

# 内存管理默认值
DEFAULT_MEMORY_THRESHOLD_MB = 8000  # 默认8GB
DEFAULT_BATCH_SIZE_PER_RESTART = 50  # 每处理N张图片后检查


def parse_args():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(
        description='漫画翻译命令行工具 - 使用与 UI 相同的翻译逻辑',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 翻译单个图片
  python -m manga_translator local -i manga.jpg
  
  # 翻译文件夹
  python -m manga_translator local -i ./manga_folder/ -o ./output/
  
  # 使用自定义配置
  python -m manga_translator local -i manga.jpg --config my_config.json
  
  # 启用子进程模式（支持内存管理，每50张图片重启子进程释放内存）
  python -m manga_translator local -i ./manga_folder/ --subprocess
  
  # 自定义内存管理参数（每20张图片重启）
  python -m manga_translator local -i ./manga_folder/ --subprocess --batch-per-restart 20
  
  # 从断点继续（需要配合 --subprocess）
  python -m manga_translator local -i ./manga_folder/ --subprocess --resume
  
  # 详细日志
  python -m manga_translator local -i manga.jpg -v
        """
    )
    
    parser.add_argument('-i', '--input', required=True, nargs='+',
                        help='输入图片或文件夹路径')
    parser.add_argument('-o', '--output', default=None,
                        help='输出目录（默认：同目录加 -translated 后缀）')
    parser.add_argument('--save-to-source-dir', action='store_true',
                        help='输出到每张原图所在目录下的结果子目录')
    parser.add_argument('--source-result-dir', default='manga_translator_work/result',
                        help='配合 --save-to-source-dir 使用的结果子目录（默认：manga_translator_work/result）')
    parser.add_argument('--config', default=None,
                        help='配置文件路径（默认：examples/config.json）')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='显示详细日志')
    parser.add_argument('--overwrite', action='store_true',
                        help='覆盖已存在的文件')
    parser.add_argument('--no-overwrite', action='store_true',
                        help='不覆盖已存在的输出文件（覆盖配置文件中的 overwrite）')
    parser.add_argument('--no-recursive', action='store_true',
                        help='输入为文件夹时只处理第一层图片')
    
    # 内存管理参数
    parser.add_argument('--subprocess', action='store_true',
                        help='启用子进程模式（支持内存管理和断点续传）')
    parser.add_argument('--memory-limit', type=int, default=DEFAULT_MEMORY_THRESHOLD_MB,
                        help=f'绝对内存限制（MB），超过后自动重启子进程（默认：{DEFAULT_MEMORY_THRESHOLD_MB}，0表示不限制）')
    parser.add_argument('--memory-percent', type=int, default=80,
                        help='内存百分比限制，超过系统总内存的这个百分比时重启（默认：80）')
    parser.add_argument('--batch-per-restart', type=int, default=DEFAULT_BATCH_SIZE_PER_RESTART,
                        help=f'每处理N张图片后重启子进程释放内存（默认：{DEFAULT_BATCH_SIZE_PER_RESTART}）')
    parser.add_argument('--resume', action='store_true',
                        help='从上次中断的位置继续（需要配合 --subprocess 使用）')
    
    # 并发模式参数
    parser.add_argument('--book-lane', action='store_true',
                        help='每個 -i 路徑視為獨立一本書，在同一程序內依序處理（模型只載入一次，批次不跨書）')
    parser.add_argument('--book-lane-stdin', action='store_true',
                        help='持久 Lane 完成後從 stdin 接收下一本書的 JSON 路徑')
    parser.add_argument('--book-lane-slots', type=int, default=1,
                        help='單一持久 Lane 程序內同時並行翻譯的書數（共享一套 GPU 模型，各書上下文獨立，預設：1）')
    parser.add_argument('--concurrent', action='store_true',
                        help='启用并发流水线模式（检测、OCR、翻译、渲染并行处理）')
    
    return parser.parse_args()


def _should_skip_existing_cli_file(file_path, cli_config, translator=None, save_info=None):
    """Reuse CLI overwrite checks across normal and subprocess local modes."""
    if cli_config.get('translate_json_only', False):
        from manga_translator.utils.path_manager import (
            get_original_txt_path,
        )
        txt_path = get_original_txt_path(file_path, create_dir=False)
        if not os.path.exists(txt_path):
            return True, f"原文文件不存在: {os.path.basename(txt_path)}"
        return False, ""

    if cli_config.get('template', False) and cli_config.get('save_text', False):
        from manga_translator.utils.path_manager import (
            get_original_txt_path,
        )
        txt_path = get_original_txt_path(file_path, create_dir=False)
        if os.path.exists(txt_path):
            return True, f"原文文件已存在: {os.path.basename(txt_path)}"
        return False, ""

    if cli_config.get('generate_and_export', False):
        from manga_translator.utils.path_manager import (
            get_translated_txt_path,
        )
        txt_path = get_translated_txt_path(file_path, create_dir=False)
        if os.path.exists(txt_path):
            return True, f"翻译文件已存在: {os.path.basename(txt_path)}"
        return False, ""

    if translator is not None and save_info is not None:
        output_path = translator._calculate_output_path(file_path, save_info)
        if os.environ.get('MANGA_BATCH_RETRY') == '1':
            from scripts.batch_retry import pending_pages
            if Path(file_path).name in pending_pages(Path(output_path).parent):
                return False, ""
        if os.path.exists(output_path):
            return True, f"输出文件已存在: {os.path.basename(file_path)}"

    return False, ""


def apply_cli_overrides(config_dict, args):
    """Use the same explicit CLI overrides in normal and subprocess local modes."""
    cli = config_dict.setdefault('cli', {})
    for key in ('use_gpu', 'disable_onnx_gpu', 'format', 'batch_size', 'attempts', 'max_image_height'):
        value = getattr(args, key, None)
        if value is not None:
            cli[key] = value
    if getattr(args, 'concurrent', False):
        cli['batch_concurrent'] = True


async def translate_files(input_paths, output_dir, config_service, verbose=False, overwrite=False, args=None, translator=None,
                          cancel_check=None):
    """翻译文件（使用 UI 层的逻辑）"""
    
    # 延迟导入，避免 --help 时加载所有模块
    import logging
    import logging.handlers

    from desktop_qt_ui.services.file_service import FileService
    from manga_translator import Config, MangaTranslator
    from manga_translator.utils import (
        get_logger,
        init_logging,
        open_pil_image,
        set_log_level,
    )
    
    with _LOGGING_INIT_LOCK:
        init_logging()
        if verbose:
            set_log_level(logging.DEBUG)
        else:
            set_log_level(logging.INFO)
        
        # 确保 manga_translator 的日志也输出到控制台
        manga_logger = logging.getLogger('manga_translator')
        manga_logger.setLevel(logging.DEBUG if verbose else logging.INFO)
        
        # 添加控制台 handler（如果还没有）
        if not any(isinstance(h, logging.StreamHandler) for h in manga_logger.handlers):
            console_handler = logging.StreamHandler()
            console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
            formatter = logging.Formatter('[%(name)s] %(message)s')
            console_handler.setFormatter(formatter)
            manga_logger.addHandler(console_handler)
        
        # 添加文件日志（与 Qt UI 相同位置和格式）
        from datetime import datetime
        
        log_dir = ROOT_DIR / 'result'
        log_dir.mkdir(exist_ok=True)
        
        # 生成带时间戳的日志文件名（与 Qt UI 格式一致）
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        log_file = log_dir / f'log_{timestamp}.txt'
        
        # 检查是否已添加文件 handler
        has_file_handler = any(
            isinstance(h, logging.FileHandler)
            for h in logging.root.handlers
        )
        
        if not has_file_handler:
            file_handler = logging.FileHandler(
                str(log_file),
                encoding='utf-8'
            )
            file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
            file_formatter = logging.Formatter(
                '%(asctime)s - %(levelname)s - [%(name)s] - %(message)s'
            )
            file_handler.setFormatter(file_formatter)
            logging.root.addHandler(file_handler)
            print(f"📝 日志文件: {log_file}")
    
    logger = get_logger('local')
    
    # 获取配置
    config = config_service.get_config()
    config_dict = config.model_dump()
    
    # 从配置文件读取 CLI 设置，命令行参数可以覆盖
    cli_config = config_dict.get('cli', {})
    
    # 应用命令行参数（如果提供了命令行参数，则覆盖配置文件）
    if verbose:
        cli_config['verbose'] = True
    else:
        verbose = cli_config.get('verbose', False)
    
    # overwrite: 命令行参数优先，否则使用配置文件
    if overwrite:
        cli_config['overwrite'] = True
    elif getattr(args, 'no_overwrite', False):
        cli_config['overwrite'] = False
        overwrite = False
    else:
        overwrite = cli_config.get('overwrite', False)
    
    apply_cli_overrides(config_dict, args)
    
    config_dict['cli'] = cli_config
    
    # 检查是否有不兼容并行的特殊模式
    load_text = cli_config.get('load_text', False)
    template = cli_config.get('template', False)
    save_text = cli_config.get('save_text', False)
    generate_and_export = cli_config.get('generate_and_export', False)
    colorize_only = cli_config.get('colorize_only', False)
    upscale_only = cli_config.get('upscale_only', False)
    inpaint_only = cli_config.get('inpaint_only', False)
    replace_translation = cli_config.get('replace_translation', False)
    
    is_template_save_mode = template and save_text
    has_incompatible_mode = (
        load_text or 
        is_template_save_mode or 
        generate_and_export or 
        colorize_only or 
        upscale_only or 
        inpaint_only or
        replace_translation
    )
    
    # 如果有不兼容模式，强制禁用并行
    if cli_config.get('batch_concurrent', False) and has_incompatible_mode:
        incompatible_modes = []
        if load_text:
            incompatible_modes.append("导入翻译")
        if is_template_save_mode:
            incompatible_modes.append("导出原文")
        if generate_and_export:
            incompatible_modes.append("导出翻译")
        if colorize_only:
            incompatible_modes.append("仅上色")
        if upscale_only:
            incompatible_modes.append("仅超分")
        if inpaint_only:
            incompatible_modes.append("仅修复")
        if replace_translation:
            incompatible_modes.append("替换翻译")
        
        print(f"⚠️  并发流水线已禁用：当前模式 [{', '.join(incompatible_modes)}] 不支持并发处理")
        cli_config['batch_concurrent'] = False
        config_dict['cli'] = cli_config
    
    print(f"\n{'='*60}")
    print(f"翻译器: {config_dict['translator']['translator']}")
    print(f"目标语言: {config_dict['translator']['target_lang']}")
    print(f"使用 GPU: {cli_config.get('use_gpu', True)}")
    print(f"禁用 ONNX GPU: {cli_config.get('disable_onnx_gpu', False)}")
    print(f"批量大小: {cli_config.get('batch_size', 1)}")
    print(f"并发模式: {'启用' if cli_config.get('batch_concurrent', False) else '禁用'}")
    print(f"覆盖已存在文件: {overwrite}")
    print(f"输出格式: {cli_config.get('format') or '保持原格式'}")
    print(f"保存质量: {cli_config.get('save_quality', 95)}")
    print(f"{'='*60}\n")
    
    # 收集所有图片文件
    file_service = FileService()
    all_files = []
    
    # 分离文件和文件夹
    folders = []
    individual_files = []
    
    for input_path in input_paths:
        input_path = os.path.abspath(input_path)
        if os.path.isfile(input_path):
            individual_files.append(input_path)
        elif os.path.isdir(input_path):
            folders.append(input_path)
    
    # 对文件夹进行自然排序（与UI模式保持一致）
    folders.sort(key=file_service._natural_sort_key)
    
    # 按文件夹分组处理
    recursive = not bool(getattr(args, 'no_recursive', False))
    for folder in folders:
        # 递归获取文件夹中的所有图片（已经使用自然排序）
        folder_files = file_service.get_image_files_from_folder(folder, recursive=recursive)
        all_files.extend(folder_files)
    
    # 处理单独添加的文件（使用自然排序）
    individual_files.sort(key=file_service._natural_sort_key)
    all_files.extend(individual_files)
    
    if not all_files:
        print("❌ 未找到图片文件")
        return {'success': 0, 'failed': 0, 'skipped': 0, 'total': 0, 'translator': translator}
    
    print(f"📁 找到 {len(all_files)} 个图片文件\n")
    
    # 确定输出目录
    if output_dir:
        final_output_dir = os.path.abspath(output_dir)
    else:
        # 使用配置文件中的输出目录，或默认规则
        if config_dict.get('app', {}).get('last_output_path'):
            final_output_dir = config_dict['app']['last_output_path']
        else:
            # 默认：在第一个输入路径旁边创建 -translated 文件夹
            first_input = input_paths[0]
            if os.path.isdir(first_input):
                final_output_dir = first_input.rstrip('/\\') + '-translated'
            else:
                final_output_dir = os.path.dirname(first_input)
    
    os.makedirs(final_output_dir, exist_ok=True)
    print(f"📤 输出目录: {final_output_dir}\n")
    
    # 准备翻译参数（像 UI 一样）
    translator_params = config_dict.get('cli', {}).copy()
    # 保存 cli 中的关键参数，避免被覆盖
    cli_attempts = translator_params.get('attempts', -1)
    translator_params.update(config_dict)
    # 恢复 cli 参数（如果 config_dict 中没有 attempts）
    if 'attempts' not in config_dict:
        translator_params['attempts'] = cli_attempts
    
    # 处理 font_path
    font_filename = config_dict.get('render', {}).get('font_path')
    if font_filename and not os.path.isabs(font_filename):
        font_full_path = os.path.join(ROOT_DIR, 'fonts', font_filename)
        if os.path.exists(font_full_path):
            translator_params['font_path'] = font_full_path
            # 同时更新 config_dict 中的 font_path
            config_dict['render']['font_path'] = font_full_path
    
    # 创建翻译器（--book-lane 时由上一本书传入，模型跨书重用）
    if translator is None:
        print("🔧 初始化翻译器...")
        translator = MangaTranslator(params=translator_params)
        print("✅ 翻译器初始化完成")
    if cancel_check is not None:
        translator.set_cancel_check_callback(cancel_check)
    
    # 创建 Config 对象
    explicit_keys = {'render', 'upscale', 'translator', 'detector', 'colorizer', 'inpainter', 'ocr'}
    config_for_translate = {k: v for k, v in config_dict.items() if k in explicit_keys}
    for key in ['kernel_size', 'mask_dilation_offset', 'force_simple_sort']:
        if key in config_dict:
            config_for_translate[key] = config_dict[key]
    
    manga_config = Config(**config_for_translate)
    
    # 准备批量数据（像 UI 一样）
    images_with_configs = []
    
    # 收集输入文件夹（用于保持目录结构）
    input_folders = set()
    for input_path in input_paths:
        if os.path.isdir(input_path):
            input_folders.add(os.path.normpath(os.path.abspath(input_path)))
    
    print("\n📁 准备图片列表...")
    # ✅ 只保存文件路径，不加载图片数据
    file_paths_with_configs = []
    for file_path in all_files:
        # 只验证文件可读性，不加载图片数据
        try:
            if os.path.exists(file_path) and os.path.isfile(file_path):
                file_paths_with_configs.append((file_path, manga_config))
            else:
                print(f"❌ 文件不存在: {os.path.basename(file_path)}")
        except Exception as e:
            print(f"❌ 无法访问: {os.path.basename(file_path)} - {e}")
    
    if not file_paths_with_configs:
        print("没有需要翻译的图片")
        return {'success': 0, 'failed': 0, 'skipped': 0, 'total': len(all_files), 'translator': translator}
    
    # 准备 save_info（像 UI 一样）
    output_format = cli_config.get('format')
    if not output_format or output_format == "不指定":
        output_format = None
    
    save_info = {
        'output_folder': final_output_dir,
        'format': output_format,
        'overwrite': overwrite,
        'input_folders': input_folders,  # 保持为 set，翻译器内部会处理
        'save_to_source_dir': bool(getattr(args, 'save_to_source_dir', False)),
        'source_result_dir': getattr(args, 'source_result_dir', 'manga_translator_work/result'),
    }
    
    # 调试：检查输出目录是否存在
    if not os.path.exists(final_output_dir):
        os.makedirs(final_output_dir, exist_ok=True)
        print(f"✅ 创建输出目录: {final_output_dir}")
    
    # 过滤掉已存在的文件（如果 overwrite=False）
    skipped_count = 0
    if not overwrite:
        print("\n🔍 检查已存在的文件（覆盖检测已禁用）...")
        filtered_file_paths = []
        for file_path, config in file_paths_with_configs:
            try:
                should_skip, skip_reason = _should_skip_existing_cli_file(
                    file_path,
                    cli_config,
                    translator=translator,
                    save_info=save_info,
                )
                
                if should_skip:
                    skipped_count += 1
                    if verbose:
                        print(f"⏭️  跳过 - {skip_reason}")
                else:
                    filtered_file_paths.append((file_path, config))
            except Exception as e:
                # 如果检查失败，默认保留
                if verbose:
                    logger.debug(f"检查文件时出错 {file_path}: {e}")
                filtered_file_paths.append((file_path, config))
        
        if skipped_count > 0:
            print(f"⏭️  已跳过 {skipped_count} 个已存在的文件（覆盖检测已禁用）")
            print("ℹ️  提示：如需重新翻译这些文件，请使用 --overwrite 参数")
            file_paths_with_configs = filtered_file_paths
        else:
            print("✅ 未发现已存在的文件，将处理所有文件")
            
    if not file_paths_with_configs:
        print("✅ 所有文件都已跳过，无需处理")
        print(f"\n{'='*60}")
        print(f"✅ 成功（跳过）: {skipped_count}")
        print("❌ 失败: 0")
        print(f"📊 总计: {len(all_files)}")
        print(f"{'='*60}")
        return {'success': 0, 'failed': 0, 'skipped': skipped_count, 'total': len(all_files), 'translator': translator}

    batch_size = cli_config.get('batch_size', 3)
    total_images = len(file_paths_with_configs)
    batch_error = None
    warning_pages = []
    total_batches = (total_images + batch_size - 1) // batch_size if batch_size > 0 else 1
    
    print(f"\n📊 批量处理模式：共 {total_images} 张图片，分 {total_batches} 个批次处理")
    print("📋 保存配置:")
    print(f"   输出目录: {final_output_dir}")
    print(f"   输出格式: {output_format or '保持原格式'}")
    print(f"   覆盖模式: {overwrite}")
    print(f"   保存质量: {cli_config.get('save_quality', 95)}")
    print(f"   批量大小: {batch_size} 张/批")
    if verbose and input_folders:
        print("   输入文件夹:")
        for folder in input_folders:
            print(f"      - {folder}")
    print()
    
    # 根据是否启用并发模式选择不同的处理方式
    use_concurrent = cli_config.get('batch_concurrent', False)
    
    try:
        print("🚀 开始翻译...")
        print("📋 传递给翻译器的 save_info:")
        print(f"   output_folder: {save_info['output_folder']}")
        print(f"   format: {save_info['format']}")
        print(f"   overwrite: {save_info['overwrite']}")
        print(f"   input_folders: {save_info['input_folders']}")
        print()
        
        import sys
        sys.stdout.flush()  # 强制刷新输出
        
        all_contexts = []
        
        if use_concurrent:
            # ✅ 并发模式：一次性传递所有文件路径，让 ConcurrentPipeline 内部管理加载
            print(f"⏳ 并发流水线模式：一次性处理 {total_images} 张图片...")
            logger.info(f"开始并发批量翻译，save_info={save_info}")
            
            # 创建带文件路径的 Image 对象（不加载数据，只设置 name 属性）
            images_with_configs = []
            for file_path, config in file_paths_with_configs:
                # 创建一个轻量级的 Image 占位符，只包含路径信息
                # ConcurrentPipeline 会根据 image.name 自己加载图片
                try:
                    image = open_pil_image(file_path, eager=False)
                    # 不调用 load()，让 ConcurrentPipeline 按需加载
                    image.name = file_path
                    images_with_configs.append((image, config))
                except Exception as e:
                    logger.error(f"Failed to open image {file_path}: {e}")
                    print(f"❌ 无法打开: {os.path.basename(file_path)} - {e}")
                    from manga_translator.utils import Context
                    error_ctx = Context()
                    error_ctx.image_name = file_path
                    error_ctx.translation_error = str(e)
                    all_contexts.append(error_ctx)
            
            if images_with_configs:
                batch_contexts = await translator.translate_batch(
                    images_with_configs,
                    save_info=save_info,
                    global_offset=0,
                    global_total=total_images
                )
                all_contexts.extend(batch_contexts)
                
                # 清理 Image 对象
                for image, _ in images_with_configs:
                    if hasattr(image, 'close'):
                        try:
                            image.close()
                        except Exception:
                            pass
                images_with_configs.clear()
                
                pass
        else:
            # ✅ 非并发模式：直接把路径交给后端，由后端按 batch_size 控制加载
            print("⏳ 开始批量翻译（由后端按批次加载图片）...")
            logger.info(f"开始批量翻译，save_info={save_info}")
            if total_images > 0:
                all_contexts = await translator.translate_batch(
                    file_paths_with_configs,
                    save_info=save_info,
                    global_offset=0,
                    global_total=total_images
                )
        contexts = all_contexts
        
        # 统计结果（像 UI 一样）
        success_count = 0
        failed_count = 0
        
        print("\n📊 翻译完成，检查结果...\n")
        logger.info(f"收到 {len(contexts)} 个翻译结果")
        
        for i, ctx in enumerate(contexts, 1):
            if ctx:
                has_result = hasattr(ctx, 'result') and ctx.result is not None
                has_success = hasattr(ctx, 'success') and ctx.success
                has_error = hasattr(ctx, 'translation_error') and ctx.translation_error
                logger.info(f"Context {i}: result={has_result}, success={has_success}, error={has_error}")
        
        for ctx in contexts:
            if ctx:
                if getattr(ctx, 'translation_warning', None):
                    warning_pages.append(ctx.image_name)
                    print(f"⚠️ 翻译需检查: {ctx.image_name} - {ctx.translation_warning}")
                # 检查是否有翻译错误
                if hasattr(ctx, 'translation_error') and ctx.translation_error:
                    failed_count += 1
                    print(f"❌ 翻译失败: {os.path.basename(ctx.image_name)}")
                    if verbose:
                        print(f"   错误: {ctx.translation_error}")
                elif hasattr(ctx, 'success') and ctx.success:
                    # 优先检查 success 标志（因为 result 可能被清理了）
                    success_count += 1
                    print(f"✅ 完成: {os.path.basename(ctx.image_name)}")
                elif ctx.result:
                    success_count += 1
                    print(f"✅ 完成: {os.path.basename(ctx.image_name)}")
                else:
                    failed_count += 1
                    print(f"❌ 翻译失败: {os.path.basename(ctx.image_name)} - 翻译结果为空")
            else:
                failed_count += 1
                print("❌ 翻译失败: 未知图片")
        
        if failed_count > 0:
            print(f"\n⚠️ 批量翻译完成：成功 {success_count}/{total_images} 张，失败 {failed_count}/{total_images} 张")
        elif warning_pages:
            print(f"\n⚠️ 批量处理完成：输出 {success_count}/{total_images} 张，{len(warning_pages)} 张翻译需检查（含原文回退）")
        else:
            print(f"\n✅ 批量翻译完成：成功 {success_count}/{total_images} 张")
        print(f"💾 文件已保存到：{final_output_dir}")
                
    except Exception as e:
        print(f"\n❌ 批量翻译错误: {e}")
        if verbose:
            import traceback
            traceback.print_exc()
        batch_error = f'{type(e).__name__}: {e}'
        # Count every page handed to the batch as failed: in the non-concurrent path
        # images_with_configs is never filled, so counting it reported 0 failures.
        success_count = 0
        failed_count = total_images
    
    # 总结
    print(f"\n{'='*60}")
    if skipped_count > 0:
        print(f"✅ 成功: {success_count} (另有 {skipped_count} 个已跳过)")
    else:
        print(f"✅ 成功: {success_count}")
    print(f"❌ 失败: {failed_count}")
    if warning_pages:
        print(f"⚠️ 翻译需检查（含原文回退）: {len(warning_pages)} 张")
    print(f"📊 总计: {len(all_files)}")
    print(f"{'='*60}")
    
    # 检查输出目录
    if os.path.exists(final_output_dir):
        output_files = [f for f in os.listdir(final_output_dir) if os.path.isfile(os.path.join(final_output_dir, f))]
        print(f"\n📁 输出目录: {final_output_dir}")
        print(f"   包含 {len(output_files)} 个文件")
        if verbose and output_files:
            for f in output_files[:10]:  # 只显示前10个
                file_path = os.path.join(final_output_dir, f)
                file_size = os.path.getsize(file_path) / 1024
                print(f"   - {f} ({file_size:.1f} KB)")
            if len(output_files) > 10:
                print(f"   ... 还有 {len(output_files) - 10} 个文件")
    else:
        print(f"\n⚠️  输出目录不存在: {final_output_dir}")
    print()
    return {'success': success_count, 'failed': failed_count, 'skipped': skipped_count,
            'warnings': len(warning_pages), 'warning_pages': warning_pages,
            'total': len(all_files), 'translator': translator, 'error': batch_error}


LANE_EVENT_PREFIX = '[LANE_EVENT] '
_LOGGING_INIT_LOCK = threading.Lock()


async def _run_book_lane_multi_slot(args, config_service, slots, verbose=False, overwrite=False):
    """Run up to `slots` independent books concurrently inside one process sharing loaded GPU models.

    Each slot thread owns its own event loop and MangaTranslator instance so per-book
    translation history, cancel callbacks, and end_book() cleanup never cross between books.
    """
    import json

    # Qt's native Windows QGuiApplication must be created on the main thread
    # before slot worker threads enter ConcurrentPipeline.process_batch().
    if config_service is not None:
        try:
            from manga_translator.rendering.text_render import _ensure_qt_runtime
            _ensure_qt_runtime()
        except Exception:
            pass

    over_memory = memory_guard(getattr(args, 'memory_percent', 0), getattr(args, 'memory_limit', 0))
    state_lock = threading.Lock()
    emit_lock = threading.Lock()
    tripped = {}
    failed_books = [0]
    books_started = [0]
    remaining_books = []
    stdin_error = []

    def cancel_check():
        with state_lock:
            if 'reason' not in tripped:
                reason = over_memory()
                if reason:
                    tripped['reason'] = reason
            return 'reason' in tripped

    def emit(event):
        with emit_lock:
            print(LANE_EVENT_PREFIX + json.dumps(event, ensure_ascii=False), flush=True)

    book_queue = queue.Queue()
    for book in args.input:
        book_queue.put(book)

    use_stdin = bool(getattr(args, 'book_lane_stdin', False))
    if use_stdin:
        def _feed_stdin():
            try:
                for line in sys.stdin:
                    path = json.loads(line)
                    if not isinstance(path, str) or not path:
                        raise ValueError('Lane book path must be a nonempty JSON string')
                    book_queue.put(path)
            except Exception as exc:
                stdin_error.append(exc)
            finally:
                for _ in range(slots):
                    book_queue.put(None)

        stdin_thread = threading.Thread(target=_feed_stdin, name='LaneStdinReader', daemon=True)
        stdin_thread.start()
    else:
        stdin_thread = None
        for _ in range(slots):
            book_queue.put(None)

    def _slot_worker():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        translator = None
        try:
            while True:
                try:
                    book = book_queue.get(timeout=0.2)
                except queue.Empty:
                    with state_lock:
                        if 'reason' in tripped:
                            break
                    continue
                if book is None:
                    break
                with state_lock:
                    should_stop = 'reason' in tripped
                    if not should_stop and books_started[0] > 0:
                        reason = over_memory()
                        if reason:
                            tripped['reason'] = reason
                            should_stop = True
                    if should_stop:
                        remaining_books.append(book)
                        for _ in range(slots):
                            book_queue.put(None)
                        break
                    books_started[0] += 1

                stats, error, interrupted = {}, None, None
                try:
                    stats = loop.run_until_complete(
                        translate_files([book], getattr(args, 'output', None), config_service,
                                        verbose=verbose, overwrite=overwrite, args=args,
                                        translator=translator, cancel_check=cancel_check)
                    ) or {}
                    translator = stats.get('translator') or translator
                    error = stats.get('error')
                except asyncio.CancelledError:
                    with state_lock:
                        reason = tripped.get('reason')
                    if reason is None:
                        raise
                    interrupted, error = 'memory', f'interrupted: {reason}'
                except Exception as exc:
                    error = f'{type(exc).__name__}: {exc}'
                finally:
                    if translator is not None:
                        translator.end_book()

                event = {'event': 'book_done', 'book': os.path.abspath(book), 'error': error,
                         'interrupted': interrupted,
                         'warning_pages': stats.get('warning_pages', []),
                         **{k: stats.get(k, 0) for k in ('success', 'failed', 'skipped', 'total', 'warnings')}}
                with state_lock:
                    failed_books[0] += bool(error or event['failed'])
                emit(event)
                if interrupted:
                    for _ in range(slots):
                        book_queue.put(None)
                    break
        finally:
            asyncio.set_event_loop(None)
            loop.close()

    workers = [
        threading.Thread(target=_slot_worker, name=f'BookLaneSlot-{idx + 1}')
        for idx in range(slots)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        await asyncio.to_thread(worker.join)
    if stdin_thread is not None and not tripped:
        await asyncio.to_thread(stdin_thread.join, 1.0)
    if stdin_error and not tripped:
        raise stdin_error[0]

    if 'reason' in tripped:
        while True:
            try:
                queued = book_queue.get_nowait()
            except queue.Empty:
                break
            if queued is not None:
                remaining_books.append(queued)
        emit({'event': 'lane_exit', 'reason': 'memory', 'detail': tripped['reason'],
              'remaining': [os.path.abspath(b) for b in remaining_books]})
        return LANE_MEMORY_EXIT
    return failed_books[0]


async def run_book_lane(args, config_service, verbose=False, overwrite=False):
    """Translate each -i path as an isolated book in one process (models loaded once).

    Each book gets its own translate_batch() run, so batches never mix books, and
    end_book() resets per-book state between books. One JSON event per book goes to
    stdout; it is a notification only, callers must still validate outputs.
    """
    slots = max(1, int(getattr(args, 'book_lane_slots', 1) or 1))
    if slots > 1:
        return await _run_book_lane_multi_slot(args, config_service, slots, verbose=verbose, overwrite=overwrite)
    import json
    over_memory = memory_guard(getattr(args, 'memory_percent', 0), getattr(args, 'memory_limit', 0))
    tripped = {}

    def cancel_check():
        # Polled by translate_batch at batch/page boundaries; finished pages are already saved.
        if 'reason' not in tripped:
            reason = over_memory()
            if reason:
                tripped['reason'] = reason
        return 'reason' in tripped

    def emit(event):
        print(LANE_EVENT_PREFIX + json.dumps(event, ensure_ascii=False), flush=True)

    translator = None
    failed_books = 0
    def books():
        yield from args.input
        if getattr(args, 'book_lane_stdin', False):
            import sys
            for line in sys.stdin:
                path = json.loads(line)
                if not isinstance(path, str) or not path:
                    raise ValueError('Lane book path must be a nonempty JSON string')
                yield path

    for index, book in enumerate(books()):
        if index and over_memory():  # between books: do not take the next one
            tripped['reason'] = over_memory()
            emit({'event': 'lane_exit', 'reason': 'memory', 'detail': tripped['reason'],
                  'remaining': [os.path.abspath(b) for b in args.input[index:]]})
            return LANE_MEMORY_EXIT
        stats, error, interrupted = {}, None, None
        try:
            stats = await translate_files([book], getattr(args, 'output', None), config_service,
                                          verbose=verbose, overwrite=overwrite, args=args,
                                          translator=translator, cancel_check=cancel_check) or {}
            translator = stats.get('translator') or translator
            error = stats.get('error')
        except asyncio.CancelledError:
            if 'reason' not in tripped:
                raise
            interrupted, error = 'memory', f"interrupted: {tripped['reason']}"
        except Exception as exc:  # keep the lane alive for the remaining books
            error = f'{type(exc).__name__}: {exc}'
        finally:
            if translator is not None:
                translator.end_book()
        event = {'event': 'book_done', 'book': os.path.abspath(book), 'error': error,
                 'interrupted': interrupted,
                  'warning_pages': stats.get('warning_pages', []),
                  **{k: stats.get(k, 0) for k in ('success', 'failed', 'skipped', 'total', 'warnings')}}
        failed_books += bool(error or event['failed'])
        emit(event)
        if interrupted:
            emit({'event': 'lane_exit', 'reason': 'memory', 'detail': tripped['reason'],
                  'remaining': [os.path.abspath(b) for b in args.input[index + 1:]]})
            return LANE_MEMORY_EXIT
    return failed_books


LANE_MEMORY_EXIT = 'memory'


def memory_guard(percent_limit=0, mb_limit=0):
    """Return a check() -> reason|None for the lane, mirroring subprocess mode's limits."""
    import psutil
    process = psutil.Process()

    def over_memory():
        if percent_limit and percent_limit > 0:
            used = psutil.virtual_memory().percent
            if used > percent_limit:
                return f'system memory {used:.1f}% > {percent_limit}%'
        if mb_limit and mb_limit > 0:
            rss = process.memory_info().rss / 1024 / 1024
            if rss > mb_limit:
                return f'process memory {rss:.0f} MB > {mb_limit} MB'
        return None
    return over_memory


async def run_local_mode(args):
    """运行 local 模式的入口函数"""
    # 延迟导入配置服务
    from desktop_qt_ui.services.config_service import ConfigService
    from desktop_qt_ui.services.file_service import FileService
    
    # 初始化配置服务
    config_service = ConfigService(str(ROOT_DIR))
    
    # 如果指定了配置文件，加载它
    config_path = getattr(args, 'config', None)
    if config_path:
        if not config_service.load_config_file(config_path):
            print(f"❌ 无法加载配置文件: {config_path}")
            sys.exit(1)
    
    # 检查是否使用子进程模式
    use_subprocess = getattr(args, 'subprocess', False)
    verbose = getattr(args, 'verbose', False)
    overwrite = getattr(args, 'overwrite', False)
    if getattr(args, 'no_overwrite', False):
        overwrite = False
    
    if use_subprocess and getattr(args, 'book_lane', False):
        print("ℹ️ --book-lane 已啟用，忽略 --subprocess（lane 本身即為有限生命週期的 worker）")
        use_subprocess = False
    if use_subprocess:
        # 子进程模式
        print("\n🔧 启用子进程模式（支持内存管理）")
        
        # 收集文件
        file_service = FileService()
        all_files = []
        input_paths = args.input
        
        folders = []
        individual_files = []
        
        for input_path in input_paths:
            input_path = os.path.abspath(input_path)
            if os.path.isfile(input_path):
                individual_files.append(input_path)
            elif os.path.isdir(input_path):
                folders.append(input_path)
        
        folders.sort(key=file_service._natural_sort_key)
        recursive = not bool(getattr(args, 'no_recursive', False))
        for folder in folders:
            folder_files = file_service.get_image_files_from_folder(folder, recursive=recursive)
            all_files.extend(folder_files)
        
        individual_files.sort(key=file_service._natural_sort_key)
        all_files.extend(individual_files)
        
        if not all_files:
            print("❌ 未找到图片文件")
            sys.exit(1)
        
        print(f"📁 找到 {len(all_files)} 个图片文件")
        
        # 确定输出目录
        output_dir = getattr(args, 'output', None)
        if not output_dir:
            config = config_service.get_config()
            if config.app.last_output_path:
                output_dir = config.app.last_output_path
            else:
                first_input = input_paths[0]
                if os.path.isdir(first_input):
                    output_dir = first_input.rstrip('/\\') + '-translated'
                else:
                    output_dir = os.path.dirname(first_input)
        
        output_dir = os.path.abspath(output_dir)
        os.makedirs(output_dir, exist_ok=True)
        print(f"📤 输出目录: {output_dir}")
        
        # 预过滤已存在的文件
        skipped_count = 0
        if not overwrite:
            print("\n🔍 预检查已存在的文件（覆盖检测已禁用）...")
            try:
                from manga_translator import MangaTranslator
                config_dict = config_service.get_config().model_dump()
                cli_config = config_dict.get('cli', {})
                output_format = cli_config.get('format')
                if not output_format or output_format == "不指定":
                    output_format = None

                save_info = {
                    'output_folder': output_dir,
                    'format': output_format,
                    'overwrite': overwrite,
                    'input_folders': set(),
                    'save_to_source_dir': bool(getattr(args, 'save_to_source_dir', False)),
                    'source_result_dir': getattr(args, 'source_result_dir', 'manga_translator_work/result'),
                }
                
                temp_translator = MangaTranslator(params=cli_config)
                
                filtered_files = []
                for file_path in all_files:
                    try:
                        should_skip, _ = _should_skip_existing_cli_file(
                            file_path,
                            cli_config,
                            translator=temp_translator,
                            save_info=save_info,
                        )
                        if should_skip:
                            skipped_count += 1
                            if verbose:
                                print(f"⏭️  跳过已存在: {os.path.basename(file_path)}")
                        else:
                            filtered_files.append(file_path)
                    except Exception:
                        filtered_files.append(file_path)
                
                if skipped_count > 0:
                    print(f"⏭️  已跳过 {skipped_count} 个已存在的文件（覆盖检测已禁用）")
                    print("ℹ️  提示：如需重新翻译这些文件，请使用 --overwrite 参数")
                    all_files = filtered_files
                else:
                    print("✅ 未发现已存在的文件，将处理所有文件")
            except Exception as e:
                print(f"⚠️ 预检查失败，将全部处理: {e}")
        
        if not all_files:
            print("✅ 所有文件都已跳过，无需处理")
            print(f"\n{'='*60}")
            print(f"✅ 成功（跳过）: {skipped_count}")
            print("❌ 失败: 0")
            print(f"📊 总计: {skipped_count}")
            print(f"{'='*60}")
            sys.exit(0)

        # 导入子进程管理器
        from .subprocess_manager import translate_with_subprocess
        
        try:
            config_dict = config_service.get_config().model_dump()
            cli_config = config_dict.get('cli', {})
            apply_cli_overrides(config_dict, args)
            cli_config['save_to_source_dir'] = bool(getattr(args, 'save_to_source_dir', False))
            cli_config['source_result_dir'] = getattr(args, 'source_result_dir', 'manga_translator_work/result')
            config_dict['cli'] = cli_config
            
            success_count, failed_count = await translate_with_subprocess(
                all_files=all_files,
                output_dir=output_dir,
                config_dict=config_dict,
                config_path=config_path,
                verbose=verbose,
                overwrite=overwrite,
                memory_limit_mb=getattr(args, 'memory_limit', DEFAULT_MEMORY_THRESHOLD_MB),
                memory_limit_percent=getattr(args, 'memory_percent', 80),
                batch_per_restart=getattr(args, 'batch_per_restart', DEFAULT_BATCH_SIZE_PER_RESTART)
            )
            if os.environ.get('MANGA_BATCH_RETRY') == '1' and len(args.input) == 1:
                import json
                from scripts.batch_retry import pending_pages
                book = Path(args.input[0]).absolute()
                warnings = [str(book / name) for name in sorted(pending_pages(book / 'result'))]
                event = dict(event='book_done', book=str(book), error=None, interrupted=None,
                             success=success_count, failed=failed_count, skipped=skipped_count,
                             total=len(all_files) + skipped_count, warnings=len(warnings), warning_pages=warnings)
                print(LANE_EVENT_PREFIX + json.dumps(event, ensure_ascii=False), flush=True)
            
            print(f"\n{'='*60}")
            if skipped_count > 0:
                print(f"✅ 成功: {success_count} (另有 {skipped_count} 个已跳过)")
                print(f"❌ 失败: {failed_count}")
                print(f"📊 总计: {len(all_files) + skipped_count}")
            else:
                print(f"✅ 成功: {success_count}")
                print(f"❌ 失败: {failed_count}")
                print(f"📊 总计: {len(all_files)}")
            print(f"💾 输出目录: {output_dir}")
            print(f"{'='*60}")
            
        except KeyboardInterrupt:
            print("\n\n⚠️  用户取消")
            sys.exit(0)
        except Exception as e:
            print(f"\n❌ 错误: {e}")
            if verbose:
                import traceback
                traceback.print_exc()
            sys.exit(1)
    elif getattr(args, 'book_lane', False):
        # 持久 lane：一個程序依序處理多本書，影像模型只載入一次
        try:
            failed_books = await run_book_lane(args, config_service, verbose=verbose, overwrite=overwrite)
        except KeyboardInterrupt:
            print("\n\n⚠️  用户取消")
            sys.exit(0)
        sys.exit(3 if failed_books == LANE_MEMORY_EXIT else 1 if failed_books else 0)
    else:
        # 原有的直接模式
        try:
            stats = await translate_files(
                args.input,
                args.output if hasattr(args, 'output') else None,
                config_service,
                verbose=verbose,
                overwrite=overwrite,
                args=args
            ) or {}
            # The GUI also needs warning evidence when persistent lanes are off.
            # Only a single directory has an unambiguous per-book receipt.
            if len(args.input) == 1 and os.path.isdir(args.input[0]):
                import json
                event = {'event': 'book_done', 'book': os.path.abspath(args.input[0]),
                         'error': stats.get('error'), 'interrupted': None,
                         'warning_pages': stats.get('warning_pages', []),
                         **{key: stats.get(key) for key in ('success', 'failed', 'skipped', 'total', 'warnings')}}
                print(LANE_EVENT_PREFIX + json.dumps(event, ensure_ascii=False), flush=True)
        except KeyboardInterrupt:
            print("\n\n⚠️  用户取消")
            sys.exit(0)
        except Exception as e:
            print(f"\n❌ 错误: {e}")
            if verbose:
                import traceback
                traceback.print_exc()
            sys.exit(1)


def main():
    """主函数（用于直接运行）"""
    # Windows 下需要这个来支持子进程
    multiprocessing.freeze_support()
    
    args = parse_args()
    asyncio.run(run_local_mode(args))


if __name__ == '__main__':
    main()

