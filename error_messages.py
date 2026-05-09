#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一的错误提示格式"""


class ErrorMessage:
    """统一的错误提示格式"""

    @staticmethod
    def format_error(error_type, details, suggestion=None, estimated_time=None):
        """格式化错误信息"""
        message = {
            "status": "error",
            "error_type": error_type,
            "message": details,
        }
        if suggestion:
            message["suggestion"] = suggestion
        if estimated_time:
            message["estimated_time"] = estimated_time
        return message

    @staticmethod
    def data_not_found(target_code):
        return ErrorMessage.format_error(
            error_type="data_not_found",
            details=f"股票 {target_code} 无本地数据",
            suggestion="请在「数据管理」中点击「全量建库」（约需15-20分钟）或「增量更新」（约需3-5分钟）",
            estimated_time="首次建库：15-20分钟；增量更新：3-5分钟"
        )

    @staticmethod
    def build_in_progress():
        return ErrorMessage.format_error(
            error_type="build_in_progress",
            details="数据建库正在进行中",
            suggestion="请等待当前任务完成后再试。可在「数据管理」面板查看进度。",
            estimated_time="剩余时间请查看进度条"
        )

    @staticmethod
    def invalid_parameters(param_name, param_value, valid_range):
        return ErrorMessage.format_error(
            error_type="invalid_parameters",
            details=f"参数 {param_name} 的值 {param_value} 不在有效范围内",
            suggestion=f"有效范围：{valid_range}。请调整参数后重试。"
        )

    @staticmethod
    def pattern_validation_failed(reason):
        return ErrorMessage.format_error(
            error_type="pattern_validation_failed",
            details=f"形态验证失败：{reason}",
            suggestion="请检查：1) 目标股票是否停牌（价格不变）2) 数据是否完整 3) 参数设置是否合理（长度2-60）"
        )

    @staticmethod
    def universe_not_found():
        return ErrorMessage.format_error(
            error_type="universe_not_found",
            details="Universe 数据文件不存在",
            suggestion="请先执行「全量建库」或「增量更新」生成 Universe 文件",
            estimated_time="全量建库约需15-20分钟"
        )

    @staticmethod
    def search_timeout():
        return ErrorMessage.format_error(
            error_type="search_timeout",
            details="形态搜索超时",
            suggestion="请尝试：1) 缩小搜索长度范围 2) 减少相似度阈值 3) 稍后重试",
        )
