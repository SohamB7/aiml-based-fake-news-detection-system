Dataset folder
==============

The dataset is not required to run the application. The trained model is already
saved in the ../model/ folder, so `py run.py` works offline.

The dataset is only needed if you want to retrain the model with
`py train_model.py`.

Option 1 (automatic): run `py train_model.py` with internet.
The script downloads the ISOT Fake News Dataset from a public
Hugging Face mirror:
https://huggingface.co/datasets/ErfanMoosaviMonazzah/fake-news-detection-dataset-English

Option 2 (manual): download from Kaggle:
https://www.kaggle.com/datasets/clmentbisaillon/fake-and-real-news-dataset
and place these two files in this folder:
    dataset/Fake.csv
    dataset/True.csv
Then run `py train_model.py`. The script will use these files.

Note: the CSV files are about 116 MB in total, so they are not included
in this repository and are ignored by git (see ../.gitignore).
