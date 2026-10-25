const path = require('path');

// webpack runs from the product root and a feature cannot add to the
// product's node_modules, so the packages these scripts import (Mustache,
// SortableJS and Tagify, at pinned versions, each with its licence) ship in
// assets/vendor/npm and are resolved from there first. The description is a
// textarea of Markdown, which the server renders (D21): no editor ships.
module.exports = {
  entry: path.resolve(__dirname, './scripts.js'),
  output: {
    filename: 'dataset.bundle.js',
    path: path.resolve(__dirname, '../dist'),
  },
  resolve: {
    modules: [path.resolve(__dirname, '../vendor/npm'), 'node_modules'],
    fallback: {},
  },
  mode: 'development',
};
