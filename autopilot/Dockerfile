FROM python:3.13.15-slim AS compile-image
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY ${SRC_PATH}/requirements.txt .
RUN python -m pip install --upgrade pip && pip install --no-cache-dir -r requirements.txt
FROM python:3.13.15-slim AS build-image
COPY --from=compile-image /opt/venv /opt/venv
ARG SRC_PATH=.
ENV PATH="/opt/venv/bin:$PATH"
ADD ${SRC_PATH}/src /src/
WORKDIR /src
ENTRYPOINT ["python3", "/src/main.py", "$@"]
