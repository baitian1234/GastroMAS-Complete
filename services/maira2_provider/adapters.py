"""模型适配层：当前模拟，服务器恢复后再连接真实模块。
真实接入须校验病例与资产归属；长时间Slurm作业另设计异步接口。
"""
def extract_document(case_id: str, asset_id: str) -> dict:
    return {"text": "这是模拟提取的报告文字。", "pages": []}

def analyze_images(case_id: str, study_id: str) -> dict:
    return {"findings_text": "这是模拟生成的影像所见。", "observations": []}
