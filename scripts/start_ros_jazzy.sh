#!/bin/bash

sudo docker compose up -d ros2

sudo docker compose ps

sudo docker compose exec ros2 /bin/bash
