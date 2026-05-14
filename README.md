For training:

python train_block_grid_graphsage_cuda.py     --num-envs 64     --env-workers -1     --rollout-steps 36     --minibatch-size 512     


For inference:

python run_block_grid_graphsage_cuda_inference.py  --read-dir .     --num-maps 1     --print-mode steps --checkpoint-path model_6x6_150M.pt