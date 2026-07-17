#!/bin/bash

docker container stop ros2-jazzy

docker container rm ros2-jazzy

docker compose up -d ros2

docker ps

docker exec -it ros2-jazzy /bin/bash
