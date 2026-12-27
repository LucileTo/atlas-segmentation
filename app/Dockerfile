# ATLAS inference app: nnU-Net v2 on CPU, served with Streamlit.
# The image contains neither weights nor data: weights are downloaded and checked at start-up.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    nnUNet_raw=/tmp/nnunet_raw \
    nnUNet_preprocessed=/tmp/nnunet_preprocessed \
    nnUNet_results=/tmp/nnunet_results \
    MODEL_ROOT=/home/appuser/model

# CPU-only PyTorch (no CUDA libraries, several GB smaller)
RUN pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cpu

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py fetch_weights.py start.sh model-signing.pub.pem ./
COPY .streamlit/ /app/.streamlit/
COPY static/ /app/static/

# Non-root user
RUN useradd --create-home --uid 10001 appuser && chmod +x /app/start.sh
USER appuser
WORKDIR /app

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')"

CMD ["/app/start.sh"]
