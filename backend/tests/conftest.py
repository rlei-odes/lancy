import os

# The offline tests never reach a model service: PDF tables stay with
# TableFormer here. Set before lancy.config reads the environment.
os.environ["TABLE_VLM"] = "false"
